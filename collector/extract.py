"""원본 → 지표 추출 — 추출기 적재 · 하루 추출 · 재추출 (PLAN §3.2).

추출기는 `sites/<id>/extract.py` 의 `extract(bundle) -> list[Metric]` 이다.
필수 값을 못 찾으면 LayoutChanged 를 던지고, 0 이나 빈 값으로 채우지 않는다(SPEC N5).
DB 는 추출이 성공했을 때만 그 날의 지표를 바꾼다.
"""

from __future__ import annotations

import importlib.util
import sqlite3
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from types import ModuleType
from typing import cast

from collector import db, rawstore
from collector.config import Paths
from collector.types import LayoutChanged, Metric, RawBundle, SiteSpec, SiteStatus

EXTRACT_FILE = "extract.py"
EXTRACT_FUNCTION = "extract"
MESSAGE_LIMIT = 200
# 매니페스트 status 가 이 값일 때만 추출한다. status 가 없는 옛 매니페스트는 추출한다.
EXTRACTABLE_STATUSES = frozenset({SiteStatus.OK.value, SiteStatus.PARTIAL.value})

Extractor = Callable[[RawBundle], list[Metric]]
Loader = Callable[[SiteSpec], Extractor | None]


@dataclass(frozen=True)
class ExtractResult:
    """사이트 하루치 추출 결과.

    Attributes:
        site: 사이트 id.
        day: 관측일.
        status: OK · LAYOUT_CHANGED · ERROR 중 하나.
        count: DB 에 쓴 지표 행 수(성공일 때만 의미가 있다).
        message: 실패 사유(짧고 비밀이 없는 글). 성공이면 빈 문자열.
    """

    site: str
    day: date
    status: SiteStatus
    count: int
    message: str


def load_extractor(site: SiteSpec) -> Extractor | None:
    """사이트 폴더의 `extract.py` 를 불러 `extract` 함수를 돌려준다.

    모듈 이름은 `creator_sites_<id>_extract` 로 유일하게 만든다.

    Args:
        site: 추출기가 있을 수 있는 사이트 설정.

    Returns:
        `extract(bundle)` 함수. 파일이 없으면 None.

    Raises:
        ImportError: 파일은 있으나 불러올 수 없을 때.
        TypeError: 모듈에 `extract` 함수가 없을 때.
    """
    path = site.dir / EXTRACT_FILE
    if not path.is_file():
        return None
    module_name = f"creator_sites_{site.id}_extract"
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"추출기를 불러올 수 없음: {site.id}")
    module: ModuleType = importlib.util.module_from_spec(spec)
    # dataclass 가 모듈을 찾을 수 있도록 실행 전에 등록한다.
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    extract_fn = getattr(module, EXTRACT_FUNCTION, None)
    if not callable(extract_fn):
        raise TypeError(f"{EXTRACT_FILE} 에 {EXTRACT_FUNCTION}(bundle) 함수가 없음: {site.id}")
    return cast(Extractor, extract_fn)


def _clip(text: str) -> str:
    """메시지를 제한 길이로 자른다."""
    return text[:MESSAGE_LIMIT]


def _result(
    site: SiteSpec, day: date, status: SiteStatus, count: int, message: str
) -> ExtractResult:
    """추출 결과를 만든다. 메시지는 제한 길이로 자른다."""
    return ExtractResult(site.id, day, status, count, _clip(message))


def _problem(site: SiteSpec, day: date, metrics: Sequence[Metric]) -> str:
    """DB 에 쓰기 전에 지표 모양을 검사한다. 문제가 없으면 빈 문자열."""
    seen: set[tuple[str, str, tuple[tuple[str, str], ...]]] = set()
    for metric in metrics:
        if metric.site != site.id:
            return "다른 사이트 지표"
        if metric.obs_date != day:
            return "다른 날짜 지표"
        if (metric.value_num is None) == (metric.value_text is None):
            return "지표 값 형식 오류"
        # 같은 (키 · 기준일 · 차원)이 두 번 나오면 DB 의 기본 키가 깨진다 — 키 이름만 알린다.
        identity = (metric.key, metric.ref_date, tuple(sorted(metric.dims.items())))
        if identity in seen:
            return f"중복 지표: {metric.key}"
        seen.add(identity)
    return ""


def extract_day(
    paths: Paths,
    conn: sqlite3.Connection,
    site: SiteSpec,
    day: date,
    *,
    run_id: int | None = None,
    loader: Callable[[SiteSpec], Extractor | None] = load_extractor,
) -> ExtractResult | None:
    """사이트 하루치 원본에서 지표를 뽑아 DB 의 그 날 지표를 바꾼다.

    성공하면 그 날의 기존 지표를 지우고 새 지표를 쓴다. 실패하면 DB 는 건드리지 않는다.

    Args:
        paths: 경로 묶음.
        conn: 지표 DB 연결.
        site: 사이트 설정.
        day: 관측일.
        run_id: 이 추출을 낸 실행 id. 재추출이면 None.
        loader: 추출기 적재 함수(테스트에서는 가짜).

    Returns:
        추출 결과. 추출기도 원본도 없으면 None.
    """
    try:
        extractor = loader(site)
    except Exception as exc:
        return _result(site, day, SiteStatus.ERROR, 0, f"추출기 적재 실패: {type(exc).__name__}")
    if extractor is None:
        return None
    try:
        bundle = rawstore.read_bundle(paths, day, site.id)
    except FileNotFoundError:
        return None
    except ValueError:
        return _result(site, day, SiteStatus.ERROR, 0, "매니페스트 읽기 실패")
    # 수집이 실패한 날(로그인 화면 · 시간 초과 등)의 원본은 지표가 아니다 — 건너뛰고 DB 는 그대로.
    status = bundle.manifest.get("status")
    if status is not None and status not in EXTRACTABLE_STATUSES:
        return None

    try:
        metrics = extractor(bundle)
    except LayoutChanged as exc:
        return _result(site, day, SiteStatus.LAYOUT_CHANGED, 0, str(exc))
    except Exception as exc:
        return _result(site, day, SiteStatus.ERROR, 0, f"추출 실패: {type(exc).__name__}")

    problem = _problem(site, day, metrics)
    if problem:
        return _result(site, day, SiteStatus.ERROR, 0, problem)

    try:
        count = db.replace_metrics(conn, site.id, day, metrics, site.extractor_version, run_id)
    except sqlite3.Error as exc:
        return _result(site, day, SiteStatus.ERROR, 0, f"저장 실패: {type(exc).__name__}")
    return _result(site, day, SiteStatus.OK, count, "")


def reextract(
    paths: Paths,
    sites: Sequence[SiteSpec],
    date_from: date | None = None,
    date_to: date | None = None,
) -> list[ExtractResult]:
    """원본이 있는 날마다 사이트 지표를 다시 뽑는다.

    Args:
        paths: 경로 묶음.
        sites: 대상 사이트 목록.
        date_from: 관측일 시작(포함). None 이면 제한 없음.
        date_to: 관측일 끝(포함). None 이면 제한 없음.

    Returns:
        추출기가 있는 날의 결과 목록(사이트 순, 날짜 순).
    """
    results: list[ExtractResult] = []
    conn = db.connect(paths.db)
    try:
        for site in sites:
            for day in rawstore.list_days(paths, site.id):
                if date_from is not None and day < date_from:
                    continue
                if date_to is not None and day > date_to:
                    continue
                result = extract_day(paths, conn, site, day)
                if result is not None:
                    results.append(result)
    finally:
        conn.close()
    return results
