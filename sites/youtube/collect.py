"""유튜브 API 수집 — 채널 · 업로드 영상 · 분석(Analytics) 보고서 (SPEC T2-2).

응답 원문은 ApiClient 가 raw/<날짜>/youtube/api/<이름>.json 에 저장한다(토큰은 남기지 않음).
분석 보고서 기간은 관측일 기준 30일 전부터 어제까지다. 400(지원하지 않는 조합)만 건너뛰고,
인증 · 쿼터 오류는 그대로 올린다.
과거 채우기(`ctx.backfill_days`)면 일별 보고서(an_daily)의 시작일만 그 일수 전으로 당긴다.
"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING, Any

from collector.apihttp import ApiError, AuthError, QuotaError

if TYPE_CHECKING:
    from collector.sitekit import ApiContext

DATA_API = "https://www.googleapis.com/youtube/v3"
ANALYTICS_API = "https://youtubeanalytics.googleapis.com/v2/reports"
MAX_UPLOAD_PAGES = 40  # 50개씩 40쪽 = 영상 2,000개까지
PLAYLIST_PAGE_SIZE = 50
VIDEO_BATCH = 50
ANALYTICS_WINDOW_DAYS = 30
UNSUPPORTED_STATUS = 400

DAILY_METRICS = (
    "views,estimatedMinutesWatched,averageViewDuration,averageViewPercentage,"
    "subscribersGained,subscribersLost,likes,comments,shares"
)
VIDEO_METRICS = "views,estimatedMinutesWatched,averageViewPercentage,likes,subscribersGained"
# 영상별 보고서는 200행씩 나눠 받는다. 200행보다 적은 쪽이 오면 끝이다(최대 5쪽).
VIDEO_REPORT_PAGE = 200
VIDEO_REPORT_MAX_PAGES = 5


def collect(ctx: ApiContext) -> None:
    """본인 채널의 정보 · 업로드 영상 · 분석 보고서를 받는다.

    업로드 재생목록이 없으면 영상 단계는 건너뛰고 분석 보고서만 받는다.

    Args:
        ctx: 사이트 설정 · 날짜 · 원본 폴더 · API 클라이언트.

    Raises:
        AuthError: 인증 실패 · 권한 없음.
        QuotaError: 쿼터 · 속도 제한 초과.
    """
    channels = ctx.client.get_json(
        "channels",
        f"{DATA_API}/channels",
        {"part": "snippet,statistics,contentDetails", "mine": "true"},
    )
    uploads = _uploads_playlist(channels)
    if uploads is not None:
        video_ids = _collect_upload_ids(ctx, uploads)
        _collect_videos(ctx, video_ids)
    _collect_analytics(ctx)


def _as_dict(value: object) -> dict[str, Any]:
    """dict 가 아니면 빈 dict 를 돌려준다."""
    return value if isinstance(value, dict) else {}


def _items(body: dict[str, Any]) -> list[dict[str, Any]]:
    """응답의 items 중 객체인 것만 모은다."""
    raw = body.get("items")
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, dict)]


def _uploads_playlist(channels: dict[str, Any]) -> str | None:
    """첫 채널의 업로드 재생목록 id. 없으면 None."""
    items = _items(channels)
    if not items:
        return None
    related = _as_dict(_as_dict(items[0].get("contentDetails")).get("relatedPlaylists"))
    uploads = related.get("uploads")
    return uploads if isinstance(uploads, str) and uploads else None


def _collect_upload_ids(ctx: ApiContext, uploads: str) -> list[str]:
    """업로드 재생목록을 최대 MAX_UPLOAD_PAGES 쪽(영상 2,000개)까지 읽어 영상 id 를 모은다."""
    ids: list[str] = []
    token: str | None = None
    for page in range(1, MAX_UPLOAD_PAGES + 1):
        params: dict[str, str | int] = {
            "part": "contentDetails",
            "maxResults": PLAYLIST_PAGE_SIZE,
            "playlistId": uploads,
        }
        if token is not None:
            params["pageToken"] = token
        body = ctx.client.get_json(f"uploads_p{page}", f"{DATA_API}/playlistItems", params)
        for item in _items(body):
            video_id = _as_dict(item.get("contentDetails")).get("videoId")
            if isinstance(video_id, str):
                ids.append(video_id)
        next_token = body.get("nextPageToken")
        if not isinstance(next_token, str) or not next_token:
            break
        token = next_token
    return ids


def _collect_videos(ctx: ApiContext, video_ids: list[str]) -> None:
    """영상 id 를 중복 없이(처음 나온 순서) 50개씩 묶어 videos_1, videos_2 ... 로 받는다."""
    unique_ids = list(dict.fromkeys(video_ids))
    for number, start in enumerate(range(0, len(unique_ids), VIDEO_BATCH), start=1):
        batch = unique_ids[start : start + VIDEO_BATCH]
        ctx.client.get_json(
            f"videos_{number}",
            f"{DATA_API}/videos",
            {"part": "snippet,statistics,contentDetails", "id": ",".join(batch)},
        )


def _window(ctx: ApiContext, days: int) -> dict[str, str | int]:
    """관측일 기준 `days` 일 전부터 어제까지의 보고서 기간 인자."""
    end = ctx.obs_date - timedelta(days=1)
    start = ctx.obs_date - timedelta(days=days)
    return {
        "ids": "channel==MINE",
        "startDate": start.isoformat(),
        "endDate": end.isoformat(),
    }


def _collect_analytics(ctx: ApiContext) -> None:
    """분석 보고서 네 개를 받는다. 400 은 건너뛰고, 인증 · 쿼터 오류는 올린다."""
    window = _window(ctx, ANALYTICS_WINDOW_DAYS)
    daily_days = ctx.backfill_days if ctx.backfill_days is not None else ANALYTICS_WINDOW_DAYS
    reports: list[tuple[str, dict[str, str | int]]] = [
        (
            "an_traffic",
            {
                "dimensions": "insightTrafficSourceType",
                "metrics": "views,estimatedMinutesWatched",
            },
        ),
        (
            "an_content_type",
            {"dimensions": "creatorContentType", "metrics": "views,estimatedMinutesWatched"},
        ),
    ]
    daily = {"dimensions": "day", "metrics": DAILY_METRICS, "sort": "day"}
    _fetch_report(ctx, "an_daily", {**_window(ctx, daily_days), **daily})
    _collect_video_report(ctx, window)
    for name, extra in reports:
        _fetch_report(ctx, name, {**window, **extra})


def _fetch_report(
    ctx: ApiContext, name: str, params: dict[str, str | int]
) -> dict[str, Any] | None:
    """보고서 한 번 호출. 400 이면 None(건너뜀), 인증 · 쿼터 오류는 올린다."""
    try:
        return ctx.client.get_json(name, ANALYTICS_API, params)
    except (AuthError, QuotaError):
        raise
    except ApiError as exc:
        if exc.status != UNSUPPORTED_STATUS:
            raise
        return None


def _collect_video_report(ctx: ApiContext, window: dict[str, str | int]) -> None:
    """영상별 보고서를 200행씩 받는다(an_videos, an_videos_p2 ...).

    startIndex 는 1, 201, 401 ... 이고, 200행보다 적은 쪽이 오거나 400 이면 멈춘다.
    최대 VIDEO_REPORT_MAX_PAGES 쪽까지만 받는다.
    """
    for page in range(1, VIDEO_REPORT_MAX_PAGES + 1):
        name = "an_videos" if page == 1 else f"an_videos_p{page}"
        params: dict[str, str | int] = {
            **window,
            "dimensions": "video",
            "metrics": VIDEO_METRICS,
            "sort": "-views",
            "maxResults": VIDEO_REPORT_PAGE,
            "startIndex": (page - 1) * VIDEO_REPORT_PAGE + 1,
        }
        body = _fetch_report(ctx, name, params)
        if body is None:
            return
        rows = body.get("rows")
        if not isinstance(rows, list) or len(rows) < VIDEO_REPORT_PAGE:
            return
