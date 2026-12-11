"""인스타그램 추출기 테스트 — 합성(가짜 숫자, 실제 모양) 화면 글자로 검사한다.

`sites/instagram/` 는 패키지가 아니므로 파일 경로로 불러온다.
"""

from __future__ import annotations

import importlib.util
import json
import shutil
import sys
from collections.abc import Callable
from datetime import date
from pathlib import Path
from types import ModuleType
from typing import cast

import pytest

from collector.types import LayoutChanged, Metric, RawBundle

ROOT = Path(__file__).resolve().parents[1]
IG_DIR = ROOT / "sites" / "instagram"
FIXTURE = ROOT / "tests" / "fixtures" / "bundles" / "instagram"
OBS = date(2026, 12, 10)


def _load_module(name: str, path: Path) -> ModuleType:
    """sites 플러그인 파일을 경로로 불러온다."""
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


_EXTRACT_MODULE = _load_module("test_instagram_extract", IG_DIR / "extract.py")
extract = cast(Callable[[RawBundle], list[Metric]], _EXTRACT_MODULE.extract)


@pytest.fixture
def bundle(tmp_path: Path) -> RawBundle:
    """합성 원본을 임시 폴더에 복사한 묶음(fixture 원본은 건드리지 않는다)."""
    dest = tmp_path / "bundle"
    shutil.copytree(FIXTURE, dest)
    manifest = json.loads((dest / "manifest.json").read_text(encoding="utf-8"))
    return RawBundle(site="instagram", obs_date=OBS, dir=dest, manifest=manifest)


def _edit_text(bundle: RawBundle, name: str, change: Callable[[str], str]) -> None:
    """임시 복사본의 쪽 글자 파일을 고친다."""
    path = bundle.dir / name
    path.write_text(change(path.read_text(encoding="utf-8")), encoding="utf-8")


def _post(metrics: list[Metric], key: str, post: str) -> float:
    """쪽 하나의 지표 값(숫자)."""
    found = [m for m in metrics if m.key == key and m.dims.get("post") == post]
    assert len(found) == 1, (key, post)
    value = found[0].value_num
    assert value is not None
    return value


def _profile(metrics: list[Metric], key: str) -> float:
    """프로필 지표 값(숫자)."""
    found = [m for m in metrics if m.key == key]
    assert len(found) == 1, key
    value = found[0].value_num
    assert value is not None
    return value


# ---------------------------------------------------------------- 프로필


def test_instagram_profile_counts_read_from_label_lines(bundle: RawBundle) -> None:
    metrics = extract(bundle)
    assert _profile(metrics, "channel.instagram.media_count") == 6643.0
    assert _profile(metrics, "channel.instagram.followers") == 3539.0
    assert _profile(metrics, "channel.instagram.follows") == 6013.0


def test_instagram_profile_metrics_use_obs_date(bundle: RawBundle) -> None:
    metrics = extract(bundle)
    found = [m for m in metrics if m.key == "channel.instagram.followers"]
    assert found[0].ref_date == "2026-12-10"
    assert found[0].dims == {}


def test_instagram_profile_missing_label_raises(bundle: RawBundle) -> None:
    _edit_text(bundle, "profile.txt", lambda t: t.replace("팔로워 3539", ""))
    with pytest.raises(LayoutChanged):
        extract(bundle)


def test_instagram_profile_page_not_ok_raises(bundle: RawBundle) -> None:
    for page in bundle.manifest["pages"]:
        if page["id"] == "profile":
            page["status"] = "error"
    with pytest.raises(LayoutChanged):
        extract(bundle)


# ---------------------------------------------------------------- 게시물 인사이트


def test_instagram_post_first_block_values(bundle: RawBundle) -> None:
    metrics = extract(bundle)
    assert _post(metrics, "channel.instagram.media_views", "FAKE001") == 254.0
    assert _post(metrics, "channel.instagram.media_views_follower_pct", "FAKE001") == 79.4
    assert _post(metrics, "channel.instagram.media_views_nonfollower_pct", "FAKE001") == 33.1
    assert _post(metrics, "channel.instagram.media_viewers", "FAKE001") == 392.0
    assert _post(metrics, "channel.instagram.media_interactions", "FAKE001") == 2.0
    assert _post(metrics, "channel.instagram.media_likes", "FAKE001") == 0.0
    assert _post(metrics, "channel.instagram.media_comments", "FAKE001") == 4.0
    assert _post(metrics, "channel.instagram.media_saves", "FAKE001") == 4.0
    assert _post(metrics, "channel.instagram.media_shares", "FAKE001") == 7.0
    assert _post(metrics, "channel.instagram.media_engaged_accounts", "FAKE001") == 7.0
    assert _post(metrics, "channel.instagram.media_profile_activity", "FAKE001") == 4.0
    assert _post(metrics, "channel.instagram.media_follows", "FAKE001") == 8.0


def test_instagram_media_ref_is_href_and_dims_use_shortcode(bundle: RawBundle) -> None:
    metrics = extract(bundle)
    refs = [m for m in metrics if m.key == "channel.instagram.media_ref"]
    assert len(refs) == 10
    first = next(m for m in refs if m.dims == {"post": "FAKE001"})
    assert first.value_text == "/p/FAKE001/"
    assert first.value_num is None


def test_instagram_post_05_other_layout_values(bundle: RawBundle) -> None:
    metrics = extract(bundle)
    assert _post(metrics, "channel.instagram.media_views", "FAKE005") == 569.0
    assert _post(metrics, "channel.instagram.media_interactions", "FAKE005") == 11.0
    assert _post(metrics, "channel.instagram.media_profile_activity", "FAKE005") == 2.0
    assert _post(metrics, "channel.instagram.media_follows", "FAKE005") == 3.0


def test_instagram_facebook_block_is_ignored(bundle: RawBundle) -> None:
    # post_03 은 Facebook 줄 뒤에 두 번째 조회수 블록이 있다 — 첫 블록 값만 읽는다.
    metrics = extract(bundle)
    assert _post(metrics, "channel.instagram.media_views", "FAKE003") == 5918.0
    assert _post(metrics, "channel.instagram.media_interactions", "FAKE003") == 53.0
    assert _post(metrics, "channel.instagram.media_likes", "FAKE003") == 42.0


def test_instagram_follower_pct_not_read_from_interactions_block(bundle: RawBundle) -> None:
    # 조회수 블록에 팔로워 비율이 없으면 상호작용 블록의 「팔로워 304%」 를 읽지 않고 건너뛴다.
    _edit_text(
        bundle,
        "post_01_insights.txt",
        lambda t: t.replace("팔로워\n79.4%\n팔로워가 아닌 사람\n33.1%\n", ""),
    )
    metrics = extract(bundle)
    pct_keys = {
        "channel.instagram.media_views_follower_pct",
        "channel.instagram.media_views_nonfollower_pct",
    }
    assert not [m for m in metrics if m.key in pct_keys and m.dims == {"post": "FAKE001"}]
    assert not [m for m in metrics if m.value_num == 304.0]
    assert _post(metrics, "channel.instagram.media_views", "FAKE001") == 254.0
    assert _post(metrics, "channel.instagram.media_interactions", "FAKE001") == 2.0


def test_instagram_follower_pct_skipped_without_reaction_marker(bundle: RawBundle) -> None:
    # 「반응」 끝 표식(연속 두 줄)이 없으면 조회수 블록이 끝까지 늘어난다. 비율은 읽지 않는다.
    _edit_text(bundle, "post_01_insights.txt", lambda t: t.replace("반응\n반응\n", "반응\n", 1))
    metrics = extract(bundle)
    pct_keys = {
        "channel.instagram.media_views_follower_pct",
        "channel.instagram.media_views_nonfollower_pct",
    }
    assert not [m for m in metrics if m.key in pct_keys and m.dims == {"post": "FAKE001"}]
    assert not [m for m in metrics if m.value_num == 304.0]
    assert _post(metrics, "channel.instagram.media_views", "FAKE001") == 254.0


def test_instagram_post_without_views_is_skipped(bundle: RawBundle) -> None:
    _edit_text(bundle, "post_02_insights.txt", lambda t: t.replace("조회수\n", ""))
    metrics = extract(bundle)
    assert not [m for m in metrics if m.dims.get("post") == "FAKE002"]
    assert _post(metrics, "channel.instagram.media_views", "FAKE001") == 254.0


def test_instagram_all_posts_without_views_raise(bundle: RawBundle) -> None:
    for index in range(1, 11):
        name = f"post_{index:02d}_insights.txt"
        _edit_text(bundle, name, lambda t: t.replace("조회수\n", ""))
    with pytest.raises(LayoutChanged):
        extract(bundle)


def test_instagram_insights_page_without_optional_label_is_skipped(bundle: RawBundle) -> None:
    _edit_text(bundle, "post_01_insights.txt", lambda t: t.replace("댓글\n", ""))
    metrics = extract(bundle)
    comments = [m for m in metrics if m.key == "channel.instagram.media_comments"]
    assert not [m for m in comments if m.dims == {"post": "FAKE001"}]
    assert _post(metrics, "channel.instagram.media_likes", "FAKE001") == 0.0


def test_instagram_posts_json_missing_raises(bundle: RawBundle) -> None:
    (bundle.dir / "posts.json").unlink()
    with pytest.raises(LayoutChanged):
        extract(bundle)


def test_instagram_posts_json_broken_raises(bundle: RawBundle) -> None:
    (bundle.dir / "posts.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(LayoutChanged):
        extract(bundle)


def test_instagram_href_with_account_segment_is_accepted(bundle: RawBundle) -> None:
    # 실제 custom.mjs 의 href 는 「/<계정>/reel/<코드>/」 꼴이다 — 계정 조각이 있어도 코드를 읽는다.
    path = bundle.dir / "posts.json"
    index = json.loads(path.read_text(encoding="utf-8"))
    index[0]["href"] = "/fakehandle/p/FAKE001/"
    path.write_text(json.dumps(index), encoding="utf-8")
    metrics = extract(bundle)
    refs = [m for m in metrics if m.key == "channel.instagram.media_ref"]
    first = next(m for m in refs if m.dims == {"post": "FAKE001"})
    assert first.value_text == "/fakehandle/p/FAKE001/"


def test_instagram_page_without_href_raises(bundle: RawBundle) -> None:
    path = bundle.dir / "posts.json"
    index = json.loads(path.read_text(encoding="utf-8"))
    index = [row for row in index if row["id"] != "post_04"]
    path.write_text(json.dumps(index), encoding="utf-8")
    with pytest.raises(LayoutChanged):
        extract(bundle)
