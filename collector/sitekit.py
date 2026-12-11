"""API 사이트 플러그인 계약 — 플러그인이 받는 문맥과 적재 (PLAN §3).

플러그인은 `sites/<id>/collect.py` 의 `collect(ctx: ApiContext) -> None` 이다.
플러그인은 `ctx.client.get_json(...)` 을 필요한 만큼 부르고, 응답 저장은 클라이언트가 한다.
"""

from __future__ import annotations

import importlib.util
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from types import ModuleType
from typing import cast

from collector.apihttp import ApiClient
from collector.types import SiteSpec

PLUGIN_FILE = "collect.py"
PLUGIN_FUNCTION = "collect"


@dataclass(frozen=True)
class ApiContext:
    """API 플러그인에 넘기는 실행 문맥.

    Attributes:
        site: 사이트 설정.
        obs_date: 관측일.
        out_dir: 사이트 날짜 폴더(원본을 쓰는 곳).
        client: 토큰이 붙은 API 클라이언트.
        backfill_days: 과거 채우기 일수. None 이면 평소 수집이다.
    """

    site: SiteSpec
    obs_date: date
    out_dir: Path
    client: ApiClient
    backfill_days: int | None = None


def load_api_plugin(site: SiteSpec) -> Callable[[ApiContext], None]:
    """사이트 폴더의 `collect.py` 를 불러 `collect` 함수를 돌려준다.

    모듈 이름은 `creator_sites_<id>_collect` 로 유일하게 만든다.

    Args:
        site: 플러그인이 있는 사이트 설정.

    Returns:
        `collect(ctx)` 함수.

    Raises:
        ImportError: `collect.py` 를 불러올 수 없을 때.
        TypeError: 모듈에 `collect` 함수가 없을 때.
    """
    path = site.dir / PLUGIN_FILE
    module_name = f"creator_sites_{site.id}_collect"
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"플러그인을 불러올 수 없음: {site.id}")
    module: ModuleType = importlib.util.module_from_spec(spec)
    # dataclass 가 모듈을 찾을 수 있도록 실행 전에 등록한다.
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    collect = getattr(module, PLUGIN_FUNCTION, None)
    if not callable(collect):
        raise TypeError(f"{PLUGIN_FILE} 에 {PLUGIN_FUNCTION}(ctx) 함수가 없음: {site.id}")
    return cast(Callable[[ApiContext], None], collect)
