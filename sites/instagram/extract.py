"""인스타그램 화면 원본 → 지표 (SPEC T2-3).

프로필 쪽은 「라벨 값」이 한 줄에 있고(예: 「팔로워 4274」), 인사이트 쪽은 라벨 다음 줄에 값이 온다.
「Facebook」 줄 뒤는 교차 게시 블록이라 읽지 않는다. 게시물 조회수가 없는 인사이트는 건너뛰고,
모든 게시물에서 조회수가 없을 때만 LayoutChanged 를 던진다.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping

from collector.textkit import lines, metric, num_after, page_file, parse_num
from collector.types import LayoutChanged, Metric, RawBundle

PREFIX = "channel.instagram"
_PROFILE_PAGE = "profile"
_POST_PAGE = re.compile(r"post_\d+")
_PROFILE_LABELS: tuple[tuple[str, str], ...] = (
    ("media_count", "게시물"),
    ("followers", "팔로워"),
    ("follows", "팔로우"),
)
_VIEWS = "조회수"
_FACEBOOK = "Facebook"
# 「이 게시물의 인사이트」 블록 시작 · 끝 라벨.
# 팔로워 · 팔로워가 아닌 사람 비율은 이 블록 안에서만 읽는다.
_VIEWS_BLOCK_END = "반응"
_POSTS_INDEX = "posts.json"
# 실제 href 는 「/<계정>/p/<코드>/」 「/<계정>/reel/<코드>/」 꼴이라 계정 조각을 허용한다.
_HREF = re.compile(r"/(?:[^/]+/)?(?:p|reel)/([A-Za-z0-9_-]+)/?")


def extract(bundle: RawBundle) -> list[Metric]:
    """인스타그램 원본 묶음에서 지표 목록을 만든다.

    Args:
        bundle: 하루 · 사이트 원본 묶음.

    Returns:
        지표 목록.

    Raises:
        LayoutChanged: 프로필 필수 값이 없거나, 모든 게시물 인사이트에 조회수가 없을 때.
    """
    metrics = _profile_metrics(bundle)
    metrics += _post_metrics(bundle)
    return metrics


def _post_index(bundle: RawBundle) -> dict[str, tuple[str, str]]:
    """posts.json 을 읽어 쪽 id → (게시물 코드, href) 로 만든다.

    custom.mjs 가 쓴 목록이다. 파일이 없거나 깨졌거나, href 가 「/p/<코드>/」 「/reel/<코드>/」
    모양이 아니면 LayoutChanged 를 던진다(슬롯 번호로 대신하지 않는다).
    """
    path = bundle.dir / _POSTS_INDEX
    if not path.is_file():
        raise LayoutChanged("posts.json 없음")
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        raise LayoutChanged("posts.json 이 깨짐") from None
    if not isinstance(rows, list):
        raise LayoutChanged("posts.json 모양이 다름")
    index: dict[str, tuple[str, str]] = {}
    for row in rows:
        if not isinstance(row, Mapping) or not isinstance(row.get("id"), str):
            continue
        href = row.get("href")
        match = _HREF.fullmatch(href) if isinstance(href, str) else None
        if match is None:
            raise LayoutChanged(f"posts.json: {row['id']} 의 href 모양이 다름")
        index[row["id"]] = (match.group(1), href)
    return index


def _profile_metrics(bundle: RawBundle) -> list[Metric]:
    """프로필 줄의 게시물 · 팔로워 · 팔로우 수. 셋 다 필수."""
    ls = lines(page_file(bundle, _PROFILE_PAGE, "text"))
    out: list[Metric] = []
    for short, label in _PROFILE_LABELS:
        value = _line_value(ls, label)
        out.append(metric(bundle, f"{PREFIX}.{short}", value))
    return out


def _line_value(ls: list[str], label: str) -> float:
    """「라벨 값」 한 줄에서 값을 읽는다. 없으면 LayoutChanged."""
    for line in ls:
        if line.startswith(label + " "):
            value = parse_num(line[len(label) :])
            if value is not None:
                return value
    raise LayoutChanged(f"profile: 「{label}」 값 없음")


def _post_metrics(bundle: RawBundle) -> list[Metric]:
    """인사이트가 있는 게시물마다 지표. 조회수가 한 게시물도 없으면 LayoutChanged."""
    out: list[Metric] = []
    checked = 0
    page_ids = _insight_page_ids(bundle)
    index = _post_index(bundle) if page_ids else {}
    for page_id in page_ids:
        checked += 1
        if page_id not in index:
            raise LayoutChanged(f"posts.json: {page_id} 항목 없음")
        code, href = index[page_id]
        text = page_file(bundle, page_id, "insights")
        rows = _insight_metrics(bundle, code, href, text)
        if rows is not None:
            out += rows
    if checked and not out:
        raise LayoutChanged("instagram: 게시물 인사이트에 「조회수」 없음")
    return out


def _insight_page_ids(bundle: RawBundle) -> list[str]:
    """상태 ok 이고 인사이트 파일이 있는 게시물 쪽 id(매니페스트 순서)."""
    pages = bundle.manifest.get("pages")
    if not isinstance(pages, list):
        return []
    ids: list[str] = []
    for page in pages:
        if not isinstance(page, Mapping):
            continue
        page_id = page.get("id")
        files = page.get("files")
        if (
            page.get("status") == "ok"
            and isinstance(page_id, str)
            and _POST_PAGE.fullmatch(page_id)
            and isinstance(files, Mapping)
            and "insights" in files
        ):
            ids.append(page_id)
    return ids


def _insight_metrics(
    bundle: RawBundle, code: str, href: str, text: str
) -> list[Metric] | None:
    """게시물 하나의 인사이트. 첫 블록에 조회수가 없으면 None(건너뜀).

    dims 의 post 는 게시물 코드(shortcode)다 — 격자 슬롯 번호는 새 게시물이 생기면 밀린다.
    """
    ls = _before_facebook(lines(text))
    views_at = _second_index(ls, _VIEWS)
    if views_at is None:
        return None
    where = code
    dims = {"post": code}
    out = [metric(bundle, f"{PREFIX}.media_ref", href, dims=dims)]
    # 조회수 값은 필수 — 두 번째 「조회수」 바로 뒤 줄(없으면 LayoutChanged).
    views = num_after(ls[views_at:], _VIEWS, where=where)
    out.append(metric(bundle, f"{PREFIX}.media_views", views, dims=dims))
    for short, value in _optional_values(ls, views_at, where).items():
        if value is not None:
            out.append(metric(bundle, f"{PREFIX}.{short}", value, dims=dims))
    return out


def _optional_values(ls: list[str], views_at: int, where: str) -> dict[str, float | None]:
    """조회수 외 인사이트 값. 라벨이 없으면 None(건너뜀).

    팔로워 · 팔로워가 아닌 사람 비율은 조회수 블록(views_at 부터 「반응」 전까지)에서만 읽는다.
    블록에 없으면 None — 상호작용 블록의 같은 이름 라벨을 읽지 않는다.
    """
    reaction_at = _second_index(ls, _VIEWS_BLOCK_END)
    # 끝 표식이 없으면 블록이 페이지 끝까지 늘어나 잘못 읽힌다. 그때는 팔로워 비율을 읽지 않는다.
    if reaction_at is None:
        follower_pct: float | None = None
        nonfollower_pct: float | None = None
    else:
        views_block = ls[views_at:reaction_at]
        follower_pct = _opt(views_block, "팔로워", where)
        nonfollower_pct = _opt(views_block, "팔로워가 아닌 사람", where)
    profile_at = ls.index("프로필 활동") if "프로필 활동" in ls else None
    follows = _opt(ls[profile_at:], "팔로우", where) if profile_at is not None else None
    interactions = (
        _opt(ls[reaction_at:], _VIEWS_BLOCK_END, where) if reaction_at is not None else None
    )
    return {
        "media_views_follower_pct": follower_pct,
        "media_views_nonfollower_pct": nonfollower_pct,
        "media_viewers": _opt(ls, "조회한 사람", where),
        "media_interactions": interactions,
        "media_likes": _opt(ls, "좋아요", where),
        "media_comments": _opt(ls, "댓글", where),
        "media_saves": _opt(ls, "저장", where),
        "media_shares": _opt(ls, "공유", where),
        "media_engaged_accounts": _opt(ls, "참여한 계정", where),
        "media_profile_activity": _opt(ls, "프로필 활동", where),
        "media_follows": follows,
    }


def _opt(ls: list[str], label: str, where: str) -> float | None:
    """라벨 뒤 값. 라벨이 없거나 숫자가 아니면 None."""
    try:
        return num_after(ls, label, where=where)
    except LayoutChanged:
        return None


def _before_facebook(ls: list[str]) -> list[str]:
    """「Facebook」 줄 앞까지만(교차 게시 블록 제외)."""
    cut = ls.index(_FACEBOOK) if _FACEBOOK in ls else len(ls)
    return ls[:cut]


def _second_index(ls: list[str], label: str) -> int | None:
    """같은 라벨이 연달아 두 줄 나올 때 두 번째 줄의 위치. 없으면 None."""
    for i in range(len(ls) - 1):
        if ls[i] == label and ls[i + 1] == label:
            return i + 1
    return None
