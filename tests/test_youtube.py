"""유튜브 플러그인 테스트 — 네트워크 없이 가짜 전송 함수로 수집 · 추출을 검사한다.

`sites/youtube/` 는 패키지가 아니므로 파일 경로로 불러온다. 원본 응답은 합성 데이터다.
"""

from __future__ import annotations

import importlib.util
import json
import shutil
import sys
import urllib.parse
import urllib.request
from collections.abc import Callable
from datetime import date
from pathlib import Path
from types import ModuleType
from typing import Any, cast

import pytest

from collector.apihttp import ApiClient, AuthError, QuotaError
from collector.sitekit import ApiContext
from collector.types import LayoutChanged, Metric, RawBundle, SiteSpec

ROOT = Path(__file__).resolve().parents[1]
YT_DIR = ROOT / "sites" / "youtube"
FIXTURE_API = ROOT / "tests" / "fixtures" / "youtube" / "api"
OBS = date(2026, 12, 10)

Handler = Callable[[str, dict[str, str]], tuple[int, dict[str, Any]]]
Collect = Callable[[ApiContext], None]


def _load_module(name: str, path: Path) -> ModuleType:
    """sites 플러그인 파일을 경로로 불러온다."""
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # dataclass 가 모듈을 찾을 수 있도록 실행 전에 등록한다(sitekit 과 같은 방식).
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


_COLLECT_MODULE = _load_module("test_youtube_collect", YT_DIR / "collect.py")
_EXTRACT_MODULE = _load_module("test_youtube_extract", YT_DIR / "extract.py")
collect = cast(Collect, _COLLECT_MODULE.collect)
extract = cast(Callable[[RawBundle], list[Metric]], _EXTRACT_MODULE.extract)


class FakeGoogle:
    """네트워크 대신 쓰는 전송 함수. 요청 주소 · 쿼리를 보고 가짜 응답을 돌려준다."""

    def __init__(self, handler: Handler) -> None:
        """핸들러(주소, 쿼리) → (상태, 본문)을 받는다."""
        self.handler = handler
        self.requests: list[tuple[str, dict[str, str]]] = []

    def __call__(
        self, req: urllib.request.Request, timeout: float
    ) -> tuple[int, dict[str, str], bytes]:
        """요청을 기록하고 가짜 응답을 JSON 바이트로 돌려준다."""
        parsed = urllib.parse.urlsplit(req.full_url)
        query = {key: values[0] for key, values in urllib.parse.parse_qs(parsed.query).items()}
        url = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
        self.requests.append((url, query))
        status, body = self.handler(url, query)
        return status, {}, json.dumps(body, ensure_ascii=False).encode("utf-8")

    def urls(self) -> list[str]:
        """요청 주소 목록(쿼리 제외)."""
        return [url for url, _query in self.requests]


def _api_error(reason: str, api_status: str) -> dict[str, Any]:
    """Google 오류 본문 모양(비밀 값 없음)."""
    return {
        "error": {
            "code": 400,
            "message": "샘플 오류",
            "status": api_status,
            "errors": [{"reason": reason}],
        }
    }


def _default_handler(url: str, query: dict[str, str]) -> tuple[int, dict[str, Any]]:
    """기본 응답: 업로드 1편 · 분석 빈 표."""
    if url.endswith("/channels"):
        return 200, {"items": [{"contentDetails": {"relatedPlaylists": {"uploads": "UU001"}}}]}
    if url.endswith("/playlistItems"):
        return 200, {"items": [{"contentDetails": {"videoId": "VID001"}}]}
    if url.endswith("/videos"):
        return 200, {"items": []}
    return 200, {"columnHeaders": [], "rows": []}


def _ctx(tmp_path: Path, handler: Handler = _default_handler) -> tuple[ApiContext, FakeGoogle]:
    """가짜 전송 함수를 쓰는 실제 ApiClient 문맥을 만든다."""
    fake = FakeGoogle(handler)
    site = SiteSpec(
        id="youtube",
        name="유튜브",
        category="channel",
        kind="api",
        schedule="daily",
        dir=YT_DIR,
    )
    client = ApiClient(tmp_path, lambda: "테스트-토큰", transport=fake)
    return ApiContext(site=site, obs_date=OBS, out_dir=tmp_path, client=client), fake


def _names(ctx: ApiContext) -> list[str]:
    """호출 이름 순서."""
    return [str(call["name"]) for call in ctx.client.calls]


# ---------------------------------------------------------------- 수집(collect)


def test_youtube_collect_requests_in_order(tmp_path: Path) -> None:
    """채널 → 업로드 → 영상 → 분석 4개 보고서 순서로 부른다."""
    ctx, fake = _ctx(tmp_path)
    collect(ctx)
    assert _names(ctx) == [
        "channels",
        "uploads_p1",
        "videos_1",
        "an_daily",
        "an_videos",
        "an_traffic",
        "an_content_type",
    ]
    channels_query = fake.requests[0][1]
    assert channels_query == {"part": "snippet,statistics,contentDetails", "mine": "true"}


def test_youtube_collect_analytics_window_and_channel_filter(tmp_path: Path) -> None:
    """분석 기간은 관측일 기준 30일 전부터 어제까지, ids 는 channel==MINE 이다."""
    ctx, fake = _ctx(tmp_path)
    collect(ctx)
    daily = next(q for url, q in fake.requests if q.get("dimensions") == "day")
    assert daily["ids"] == "channel==MINE"
    assert daily["startDate"] == "2026-11-10"
    assert daily["endDate"] == "2026-12-09"
    assert daily["sort"] == "day"
    assert daily["metrics"] == (
        "views,estimatedMinutesWatched,averageViewDuration,averageViewPercentage,"
        "subscribersGained,subscribersLost,likes,comments,shares"
    )
    videos = next(q for url, q in fake.requests if q.get("dimensions") == "video")
    assert videos["sort"] == "-views"
    assert videos["maxResults"] == "200"


def test_youtube_collect_paginates_uploads_with_page_token(tmp_path: Path) -> None:
    """nextPageToken 이 있으면 다음 쪽을 pageToken 으로 부르고, 없으면 멈춘다."""

    def handler(url: str, query: dict[str, str]) -> tuple[int, dict[str, Any]]:
        if url.endswith("/channels"):
            return 200, {"items": [{"contentDetails": {"relatedPlaylists": {"uploads": "UU001"}}}]}
        if url.endswith("/playlistItems"):
            if "pageToken" not in query:
                return 200, {
                    "items": [{"contentDetails": {"videoId": "VID001"}}],
                    "nextPageToken": "PAGE2",
                }
            return 200, {"items": [{"contentDetails": {"videoId": "VID002"}}]}
        return _default_handler(url, query)

    ctx, fake = _ctx(tmp_path, handler)
    collect(ctx)
    playlist_requests = [q for url, q in fake.requests if url.endswith("/playlistItems")]
    assert len(playlist_requests) == 2
    assert playlist_requests[0] == {
        "part": "contentDetails",
        "maxResults": "50",
        "playlistId": "UU001",
    }
    assert playlist_requests[1]["pageToken"] == "PAGE2"
    assert [n for n in _names(ctx) if n.startswith("uploads_")] == ["uploads_p1", "uploads_p2"]
    video_request = next(q for url, q in fake.requests if url.endswith("/videos"))
    assert video_request["id"] == "VID001,VID002"


def test_youtube_collect_stops_after_forty_upload_pages(tmp_path: Path) -> None:
    """토큰이 계속 와도 업로드 쪽은 40쪽(영상 2,000개)에서 멈춘다."""

    def handler(url: str, query: dict[str, str]) -> tuple[int, dict[str, Any]]:
        if url.endswith("/playlistItems"):
            return 200, {
                "items": [{"contentDetails": {"videoId": "VID001"}}],
                "nextPageToken": "MORE",
            }
        return _default_handler(url, query)

    ctx, _fake = _ctx(tmp_path, handler)
    collect(ctx)
    uploads = [n for n in _names(ctx) if n.startswith("uploads_")]
    assert uploads == [f"uploads_p{i}" for i in range(1, 41)]


def test_youtube_collect_batches_video_ids_by_fifty(tmp_path: Path) -> None:
    """영상 id 는 50개씩 묶어 videos_1, videos_2 ... 로 부른다."""
    ids = [f"VID{i:03d}" for i in range(1, 121)]

    def handler(url: str, query: dict[str, str]) -> tuple[int, dict[str, Any]]:
        if url.endswith("/playlistItems"):
            return 200, {"items": [{"contentDetails": {"videoId": v}} for v in ids]}
        return _default_handler(url, query)

    ctx, fake = _ctx(tmp_path, handler)
    collect(ctx)
    video_calls = [q for url, q in fake.requests if url.endswith("/videos")]
    batches = [q["id"].split(",") for q in video_calls]
    assert [len(b) for b in batches] == [50, 50, 20]
    assert [n for n in _names(ctx) if n.startswith("videos_")] == [
        "videos_1",
        "videos_2",
        "videos_3",
    ]
    assert [vid for batch in batches for vid in batch] == ids


def test_youtube_collect_dedupes_video_ids_keeping_first_order(tmp_path: Path) -> None:
    """같은 영상 id 가 두 번 나와도 한 번만 부르고, 처음 나온 순서를 지킨다."""
    ids = ["VID002", "VID001", "VID002", "VID003", "VID001"]

    def handler(url: str, query: dict[str, str]) -> tuple[int, dict[str, Any]]:
        if url.endswith("/playlistItems"):
            return 200, {"items": [{"contentDetails": {"videoId": v}} for v in ids]}
        return _default_handler(url, query)

    ctx, fake = _ctx(tmp_path, handler)
    collect(ctx)
    video_calls = [q for url, q in fake.requests if url.endswith("/videos")]
    assert [q["id"] for q in video_calls] == ["VID002,VID001,VID003"]


def test_youtube_collect_skips_videos_when_playlist_empty(tmp_path: Path) -> None:
    """업로드 영상이 하나도 없으면 영상 요청은 하지 않는다."""

    def handler(url: str, query: dict[str, str]) -> tuple[int, dict[str, Any]]:
        if url.endswith("/playlistItems"):
            return 200, {"items": []}
        return _default_handler(url, query)

    ctx, _fake = _ctx(tmp_path, handler)
    collect(ctx)
    assert not any(n.startswith("videos_") for n in _names(ctx))
    assert "an_daily" in _names(ctx)


def _video_rows(start: int, count: int) -> dict[str, Any]:
    """영상별 분석 표 응답(가짜 id · 가짜 숫자)."""
    return {
        "columnHeaders": [{"name": "video"}, {"name": "views"}],
        "rows": [[f"FAKEVID{n:04d}", 1] for n in range(start, start + count)],
    }


def test_youtube_collect_pages_video_report_until_short_page(tmp_path: Path) -> None:
    """an_videos 는 200행씩 startIndex 를 올려 받고, 200행보다 적은 쪽에서 멈춘다."""

    def handler(url: str, query: dict[str, str]) -> tuple[int, dict[str, Any]]:
        if query.get("dimensions") == "video":
            if query["startIndex"] == "1":
                return 200, _video_rows(1, 200)
            return 200, _video_rows(201, 3)
        return _default_handler(url, query)

    ctx, fake = _ctx(tmp_path, handler)
    collect(ctx)
    video_queries = [q for _url, q in fake.requests if q.get("dimensions") == "video"]
    assert [q["startIndex"] for q in video_queries] == ["1", "201"]
    assert all(q["maxResults"] == "200" for q in video_queries)
    names = _names(ctx)
    assert "an_videos" in names and "an_videos_p2" in names
    assert "an_videos_p3" not in names
    assert names.index("an_videos_p2") < names.index("an_traffic")


def test_youtube_collect_video_report_stops_at_five_pages(tmp_path: Path) -> None:
    """200행으로 꽉 찬 쪽이 계속 와도 최대 5쪽까지만 받는다."""

    def handler(url: str, query: dict[str, str]) -> tuple[int, dict[str, Any]]:
        if query.get("dimensions") == "video":
            return 200, _video_rows(1, 200)
        return _default_handler(url, query)

    ctx, fake = _ctx(tmp_path, handler)
    collect(ctx)
    video_queries = [q for _url, q in fake.requests if q.get("dimensions") == "video"]
    assert [q["startIndex"] for q in video_queries] == ["1", "201", "401", "601", "801"]
    names = _names(ctx)
    assert "an_videos_p5" in names
    assert "an_videos_p6" not in names


@pytest.mark.parametrize("failing", ["an_daily", "an_videos", "an_traffic", "an_content_type"])
def test_youtube_collect_skips_analytics_bad_request(tmp_path: Path, failing: str) -> None:
    """분석 보고서가 400(지원하지 않는 조합)이면 건너뛰고 다음 보고서를 부른다."""
    dimension = {
        "an_daily": "day",
        "an_videos": "video",
        "an_traffic": "insightTrafficSourceType",
        "an_content_type": "creatorContentType",
    }[failing]

    def handler(url: str, query: dict[str, str]) -> tuple[int, dict[str, Any]]:
        if query.get("dimensions") == dimension:
            return 400, _api_error("badRequest", "INVALID_ARGUMENT")
        return _default_handler(url, query)

    ctx, _fake = _ctx(tmp_path, handler)
    collect(ctx)
    names = _names(ctx)
    assert names[-1] == "an_content_type"
    assert failing in names


@pytest.mark.parametrize(
    ("status", "body", "error_type"),
    [
        (401, _api_error("authError", "UNAUTHENTICATED"), AuthError),
        (403, _api_error("insufficientPermissions", "PERMISSION_DENIED"), AuthError),
        (403, _api_error("quotaExceeded", "PERMISSION_DENIED"), QuotaError),
    ],
)
def test_youtube_collect_propagates_auth_and_quota_errors(
    tmp_path: Path,
    status: int,
    body: dict[str, Any],
    error_type: type[Exception],
) -> None:
    """인증 · 쿼터 오류는 건너뛰지 않고 그대로 올린다."""

    def handler(url: str, query: dict[str, str]) -> tuple[int, dict[str, Any]]:
        if query.get("dimensions") == "day":
            return status, body
        return _default_handler(url, query)

    ctx, _fake = _ctx(tmp_path, handler)
    with pytest.raises(error_type):
        collect(ctx)
    assert "an_daily" in _names(ctx)
    assert "an_videos" not in _names(ctx)


# ---------------------------------------------------------------- 추출(extract)


@pytest.fixture
def bundle(tmp_path: Path) -> RawBundle:
    """합성 응답을 임시 폴더에 복사한 원본 묶음."""
    shutil.copytree(FIXTURE_API, tmp_path / "api")
    return RawBundle(site="youtube", obs_date=OBS, dir=tmp_path, manifest={})


def _edit(bundle: RawBundle, name: str, change: Callable[[dict[str, Any]], None]) -> None:
    """임시 복사본의 응답 기록을 고친다(fixture 원본은 건드리지 않는다)."""
    path = bundle.dir / "api" / f"{name}.json"
    record: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    change(record)
    path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")


def _find(metrics: list[Metric], key: str) -> list[Metric]:
    """키가 같은 지표 목록."""
    return [m for m in metrics if m.key == key]


def test_youtube_extract_channel_statistics(bundle: RawBundle) -> None:
    """채널 구독자 · 누적 조회 · 영상 수를 관측일 값으로 낸다."""
    metrics = extract(bundle)
    subs = _find(metrics, "channel.youtube.subscribers")
    assert len(subs) == 1
    assert subs[0].value_num == 792.0
    assert subs[0].ref_date == "2026-12-10"
    assert subs[0].obs_date == OBS
    assert _find(metrics, "channel.youtube.views_total")[0].value_num == 40158.0
    assert _find(metrics, "channel.youtube.video_count")[0].value_num == 0.0


def test_youtube_extract_daily_rows_one_per_day(bundle: RawBundle) -> None:
    """일별 행마다 지표를 하나씩 내고, 날짜를 ref_date 로 쓴다."""
    metrics = extract(bundle)
    views = _find(metrics, "channel.youtube.views")
    assert [(m.ref_date, m.value_num) for m in views] == [
        ("2026-12-08", 378.0),
        ("2026-12-09", 553.0),
    ]
    watch = _find(metrics, "channel.youtube.watch_minutes")
    assert watch[1].value_num == 956.0
    assert _find(metrics, "channel.youtube.avg_view_duration_s")[0].value_num == 825.0
    assert _find(metrics, "channel.youtube.avg_view_pct")[0].value_num == 32.5


def test_youtube_extract_subscriber_net_is_gained_minus_lost(bundle: RawBundle) -> None:
    """subs_net 은 획득 − 이탈이다."""
    nets = _find(extract(bundle), "channel.youtube.subs_net")
    assert [(m.ref_date, m.value_num) for m in nets] == [
        ("2026-12-08", -8.0),
        ("2026-12-09", 1.0),
    ]


def test_youtube_extract_maps_daily_columns_by_name_not_position(bundle: RawBundle) -> None:
    """열 순서를 뒤집어도 열 이름으로 찾아 같은 값을 낸다."""
    original = _find(extract(bundle), "channel.youtube.views")

    def reverse(record: dict[str, Any]) -> None:
        body = record["body"]
        body["columnHeaders"] = list(reversed(body["columnHeaders"]))
        body["rows"] = [list(reversed(row)) for row in body["rows"]]

    _edit(bundle, "an_daily", reverse)
    shuffled = _find(extract(bundle), "channel.youtube.views")
    assert [(m.ref_date, m.value_num) for m in shuffled] == [
        (m.ref_date, m.value_num) for m in original
    ]


def test_youtube_extract_daily_without_rows_gives_no_daily_metrics(bundle: RawBundle) -> None:
    """rows 가 없는 빈 보고서는 일별 지표 0개로 본다(오류 아님)."""

    def drop_rows(record: dict[str, Any]) -> None:
        del record["body"]["rows"]

    _edit(bundle, "an_daily", drop_rows)
    assert _find(extract(bundle), "channel.youtube.views") == []


def test_youtube_extract_failed_analytics_file_is_skipped(bundle: RawBundle) -> None:
    """상태가 400 으로 저장된 분석 파일은 없는 것으로 보고 건너뛴다."""

    def mark_failed(record: dict[str, Any]) -> None:
        record["status"] = 400
        record["body"] = _api_error("badRequest", "INVALID_ARGUMENT")

    _edit(bundle, "an_daily", mark_failed)
    metrics = extract(bundle)
    assert _find(metrics, "channel.youtube.views") == []
    assert _find(metrics, "channel.youtube.subscribers")


def test_youtube_extract_video_metrics_per_video(bundle: RawBundle) -> None:
    """영상마다 조회 · 좋아요 · 댓글을 video 차원으로 내고, 제목 · 게시일은 글자로 낸다."""
    metrics = extract(bundle)
    views = _find(metrics, "channel.youtube.video_views")
    assert {m.dims["video"]: m.value_num for m in views} == {
        "VID001": 6214.0,
        "VID002": 985.0,
        "VID003": 420.0,
    }
    titles = _find(metrics, "channel.youtube.video_title")
    first = next(m for m in titles if m.dims == {"video": "VID001"})
    assert first.value_text == "샘플 영상 8"
    assert first.value_num is None
    published_all = _find(metrics, "channel.youtube.video_published")
    published = next(m for m in published_all if m.dims == {"video": "VID001"})
    assert published.value_text == "2026-09-05"


def test_youtube_extract_duplicate_video_across_files_keeps_first(bundle: RawBundle) -> None:
    """같은 영상이 videos_1 과 videos_2 에 모두 있으면 먼저 나온 쪽(videos_1)만 낸다."""
    shutil.copy(bundle.dir / "api" / "videos_1.json", bundle.dir / "api" / "videos_2.json")
    _edit(
        bundle,
        "videos_2",
        lambda record: record["body"]["items"][0]["statistics"].update({"viewCount": "9999"}),
    )
    metrics = extract(bundle)
    views = _find(metrics, "channel.youtube.video_views")
    assert len(views) == 3
    first = next(m for m in views if m.dims == {"video": "VID001"})
    assert first.value_num == 6214.0
    assert len({(m.key, m.ref_date, tuple(m.dims.items())) for m in metrics}) == len(metrics)


def test_youtube_extract_reads_every_video_report_page(bundle: RawBundle) -> None:
    """an_videos_p2 · p3 ... 도 an_videos 와 같이 읽는다(영상 id 는 쪽마다 다르다)."""
    shutil.copy(bundle.dir / "api" / "an_videos.json", bundle.dir / "api" / "an_videos_p2.json")
    _edit(
        bundle,
        "an_videos_p2",
        lambda record: record["body"]["rows"].__setitem__(0, ["FAKEVID9999", 7, 50.0, 66.9, 1, 0]),
    )
    metrics = extract(bundle)
    window = _find(metrics, "channel.youtube.window_video_views")
    ids = {m.dims["video"] for m in window}
    assert "FAKEVID9999" in ids
    assert len(window) == len({(m.ref_date, m.dims["video"]) for m in window})


def test_youtube_extract_missing_video_stat_is_skipped(bundle: RawBundle) -> None:
    """댓글 수가 없는 영상은 댓글 지표만 빠진다(오류 아님)."""
    comments = _find(extract(bundle), "channel.youtube.video_comments")
    assert {m.dims["video"] for m in comments} == {"VID001", "VID003"}


def test_youtube_extract_window_video_metrics_use_period_ref(bundle: RawBundle) -> None:
    """분석 영상 지표의 ref_date 는 url 의 startDate..endDate 기간이다."""
    metrics = extract(bundle)
    window = _find(metrics, "channel.youtube.window_video_views")
    assert {m.dims["video"]: m.value_num for m in window} == {"VID001": 815.0, "VID003": 38.0}
    assert {m.ref_date for m in window} == {"2026-11-10..2026-12-09"}
    minutes = _find(metrics, "channel.youtube.window_video_minutes")
    assert {m.dims["video"]: m.value_num for m in minutes}["VID001"] == 530.0
    pct = _find(metrics, "channel.youtube.window_video_avg_view_pct")
    assert {m.dims["video"]: m.value_num for m in pct}["VID003"] == 59.0


def test_youtube_extract_traffic_and_content_type(bundle: RawBundle) -> None:
    """유입 경로 · 콘텐츠 종류별 조회를 기간 ref_date 로 낸다."""
    metrics = extract(bundle)
    traffic = _find(metrics, "channel.youtube.traffic_views")
    assert {m.dims["source"]: m.value_num for m in traffic} == {
        "SUBSCRIBER": 452.0,
        "YT_SEARCH": 562.0,
    }
    assert {m.ref_date for m in traffic} == {"2026-11-10..2026-12-09"}
    content = _find(metrics, "channel.youtube.content_type_views")
    assert {m.dims["type"]: m.value_num for m in content} == {
        "VIDEO_ON_DEMAND": 250.0,
        "SHORTS": 815.0,
    }


def test_youtube_extract_optional_files_missing_are_skipped(tmp_path: Path) -> None:
    """선택 파일(분석 · 영상)이 없으면 그 지표만 빠진다."""
    shutil.copytree(FIXTURE_API, tmp_path / "api")
    for name in ("an_daily", "an_videos", "an_traffic", "an_content_type", "videos_1"):
        (tmp_path / "api" / f"{name}.json").unlink()
    bundle = RawBundle(site="youtube", obs_date=OBS, dir=tmp_path, manifest={})
    metrics = extract(bundle)
    keys = {m.key for m in metrics}
    assert keys == {
        "channel.youtube.subscribers",
        "channel.youtube.views_total",
        "channel.youtube.video_count",
    }


def test_youtube_extract_missing_channels_raises(tmp_path: Path) -> None:
    """채널 원본이 없으면 LayoutChanged 다."""
    shutil.copytree(FIXTURE_API, tmp_path / "api")
    (tmp_path / "api" / "channels.json").unlink()
    bundle = RawBundle(site="youtube", obs_date=OBS, dir=tmp_path, manifest={})
    with pytest.raises(LayoutChanged):
        extract(bundle)


def test_youtube_extract_missing_statistics_raises(bundle: RawBundle) -> None:
    """채널 항목에 statistics 가 없으면 LayoutChanged 다(0 으로 채우지 않는다)."""

    def drop_statistics(record: dict[str, Any]) -> None:
        del record["body"]["items"][0]["statistics"]

    _edit(bundle, "channels", drop_statistics)
    with pytest.raises(LayoutChanged):
        extract(bundle)


def test_youtube_extract_renamed_column_raises(bundle: RawBundle) -> None:
    """분석 표의 필수 열 이름이 바뀌면 LayoutChanged 다."""

    def rename(record: dict[str, Any]) -> None:
        for header in record["body"]["columnHeaders"]:
            if header["name"] == "insightTrafficSourceType":
                header["name"] = "trafficSource"

    _edit(bundle, "an_traffic", rename)
    with pytest.raises(LayoutChanged):
        extract(bundle)


def test_youtube_extract_window_without_period_raises(bundle: RawBundle) -> None:
    """url 에 기간 파라미터가 없으면 LayoutChanged 다."""

    def strip_period(record: dict[str, Any]) -> None:
        record["url"] = "https://youtubeanalytics.googleapis.com/v2/reports?dimensions=video"

    _edit(bundle, "an_videos", strip_period)
    with pytest.raises(LayoutChanged):
        extract(bundle)


# ---------------------------------------------------------------- 화면 보조: 48시간 조회수
# 채널 전체 48시간 조회수는 분석 개요 쪽(overview)의 정확한 라벨 「48시간 조회수」 다음 줄에 있다.
# 대시보드의 「지난 48시간 · 조회수」는 인기 콘텐츠 한 편의 값 — 읽지 않는다(12-10 실데이터).


def _overview_bundle(tmp_path: Path, text: str | None, page_id: str = "overview") -> RawBundle:
    """API 응답 복사본 + (있으면) 화면 글자 한 쪽을 가진 묶음."""
    shutil.copytree(FIXTURE_API, tmp_path / "api")
    pages: list[dict[str, Any]] = []
    if text is not None:
        (tmp_path / f"{page_id}.txt").write_text(text, encoding="utf-8")
        pages.append({"id": page_id, "status": "ok", "files": {"text": f"{page_id}.txt"}})
    return RawBundle(site="youtube", obs_date=OBS, dir=tmp_path, manifest={"pages": pages})


def test_youtube_extract_views_48h_from_overview_label(tmp_path: Path) -> None:
    text = "구독자 수\n+29\n48시간 조회수\n1,520\n1,000\n500\n0\n총 구독자 수\n321\n"
    found = _find(extract(_overview_bundle(tmp_path, text)), "channel.youtube.views_48h")
    assert [(m.value_num, m.ref_date) for m in found] == [(1520.0, "2026-12-10")]


def test_youtube_extract_views_48h_ignores_top_content_label(tmp_path: Path) -> None:
    # 대시보드 「인기 콘텐츠」 모양 — 제목 속 숫자 · 영상 한 편 값을 채널 값으로 읽으면 안 된다
    text = "인기 콘텐츠\n지난 48시간 · 조회수\n새 노선 10개를 지도로\n3.4천\n"
    for page_id in ("overview", "dashboard"):
        sub = tmp_path / page_id
        sub.mkdir()
        bundle = _overview_bundle(sub, text, page_id)
        assert _find(extract(bundle), "channel.youtube.views_48h") == []


def test_youtube_extract_views_48h_skipped_when_next_line_not_number(tmp_path: Path) -> None:
    bundle = _overview_bundle(tmp_path, "48시간 조회수\n데이터 없음\n")
    assert _find(extract(bundle), "channel.youtube.views_48h") == []


def test_youtube_extract_views_48h_skipped_without_overview_page(tmp_path: Path) -> None:
    assert _find(extract(_overview_bundle(tmp_path, None)), "channel.youtube.views_48h") == []
