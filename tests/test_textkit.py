"""textkit 단위 테스트 — 숫자 · 날짜 · 길이 읽기, 라벨 옆 값, 쪽 파일, 지표 만들기."""

import datetime
import json
from pathlib import Path
from typing import Any

import pytest

from collector import textkit
from collector.types import LayoutChanged, RawBundle

OBS = datetime.date(2026, 12, 10)


def _bundle(tmp_path: Path, manifest: dict[str, Any], site: str = "alpha") -> RawBundle:
    """매니페스트를 담은 원본 묶음을 만든다. 파일은 bundle.dir 아래에 둔다."""
    folder = tmp_path / OBS.isoformat() / site
    folder.mkdir(parents=True, exist_ok=True)
    return RawBundle(site=site, obs_date=OBS, dir=folder, manifest=manifest)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1,234", 1234.0),
        ("5.7만", 57_000.0),
        ("12.3%", 12.3),
        ("65초", 65.0),
        ("91뷰", 91.0),
        ("-9", -9.0),
        ("−9", -9.0),
        ("₩1,200", 1200.0),
        ("1.5K", 1500.0),
        ("2천", 2000.0),
        ("3억", 300_000_000.0),
        ("  42  ", 42.0),
    ],
)
def test_textkit_parse_num_reads_first_number(text: str, expected: float) -> None:
    """콤마 · 단위(만 · 천 · 억 · K) · 기호가 붙은 글자에서 첫 숫자를 읽는다."""
    assert textkit.parse_num(text) == pytest.approx(expected)


@pytest.mark.parametrize("text", ["", "없음", "--", "구독자"])
def test_textkit_parse_num_returns_none_without_digits(text: str) -> None:
    """숫자가 없으면 None 을 돌려준다(0 으로 채우지 않는다)."""
    assert textkit.parse_num(text) is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2026.12.09", datetime.date(2026, 12, 9)),
        ("2026.12.09.", datetime.date(2026, 12, 9)),
        ("2026-12-09", datetime.date(2026, 12, 9)),
        ("2026. 12. 9.", datetime.date(2026, 12, 9)),
        ("작성 2026/1/5 끝", datetime.date(2026, 1, 5)),
    ],
)
def test_textkit_parse_date_reads_common_forms(text: str, expected: datetime.date) -> None:
    """점 · 하개 · 슬래시 구분과 뒤따르는 점을 모두 읽는다."""
    assert textkit.parse_date(text) == expected


@pytest.mark.parametrize("text", ["날짜 없음", "2026.13.01", "2026.02.30"])
def test_textkit_parse_date_returns_none_for_invalid(text: str) -> None:
    """날짜 모양이 없거나 실제 없는 날짜면 None."""
    assert textkit.parse_date(text) is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1:23", 83.0),
        ("1:02:03", 3723.0),
        (" 1:23 ", 83.0),
        ("65초", 65.0),
        ("3분 5초", 185.0),
        ("1시간 2분", 3720.0),
    ],
)
def test_textkit_parse_duration_s_to_seconds(text: str, expected: float) -> None:
    """시:분:초 표기와 한글 단위 표기를 초로 바꾼다."""
    assert textkit.parse_duration_s(text) == pytest.approx(expected)


def test_textkit_parse_duration_s_returns_none_when_unreadable() -> None:
    """길이 꼴이 아니면 None."""
    assert textkit.parse_duration_s("없음") is None


def test_textkit_lines_strips_and_drops_blank_lines() -> None:
    """줄마다 앞뒤 공백을 벗기고 빈 줄은 뺀다."""
    assert textkit.lines("  구독자 \n\n   1,234  \r\n\t\n끝") == ["구독자", "1,234", "끝"]


def test_textkit_text_after_returns_next_line_by_default() -> None:
    """라벨과 같은 줄을 찾아 한 줄 뒤 글자를 돌려준다."""
    ls = ["조회수", "1,234", "좋아요"]
    assert textkit.text_after(ls, "조회수", where="alpha/home") == "1,234"


def test_textkit_text_after_supports_offset() -> None:
    """offset 으로 몇 줄 뒤인지 정한다."""
    ls = ["라벨", "앞", "값"]
    assert textkit.text_after(ls, "라벨", where="w", offset=2) == "값"


def test_textkit_text_after_raises_when_label_missing() -> None:
    """라벨이 없으면 LayoutChanged, 메시지에 쪽 이름과 라벨이 들어간다."""
    with pytest.raises(LayoutChanged, match="alpha/home: 라벨 없음 「조회수」"):
        textkit.text_after(["다른 글"], "조회수", where="alpha/home")


def test_textkit_text_after_raises_when_no_value_after_label() -> None:
    """라벨이 마지막 줄이면 값이 없으므로 LayoutChanged."""
    with pytest.raises(LayoutChanged, match="뒤에 값 없음"):
        textkit.text_after(["조회수"], "조회수", where="w")


def test_textkit_text_after_raises_on_negative_index() -> None:
    """offset 이 음수라 앞으로 벗어나면 LayoutChanged(뒤에서부터 세지 않는다)."""
    with pytest.raises(LayoutChanged, match="뒤에 값 없음"):
        textkit.text_after(["라벨", "x"], "라벨", where="w", offset=-1)


def test_textkit_num_after_reads_number_below_label() -> None:
    """라벨 다음 줄의 숫자를 읽는다."""
    assert textkit.num_after(["구독자", "1,234명"], "구독자", where="w") == 1234.0


def test_textkit_num_after_raises_when_value_not_number() -> None:
    """라벨 뒤 값이 숫자가 아니면 LayoutChanged."""
    with pytest.raises(LayoutChanged, match="숫자가 아님"):
        textkit.num_after(["구독자", "알 수 없음"], "구독자", where="w")


def test_textkit_num_before_reads_number_above_label() -> None:
    """값 다음 줄에 라벨이 오는 화면(위키독스 꼴)에서 바로 앞 줄 숫자를 읽는다."""
    assert textkit.num_before(["1,020", "판매 부수"], "판매 부수", where="w") == 1020.0


def test_textkit_num_before_raises_when_label_first_line() -> None:
    """라벨이 첫 줄이면 앞 줄이 없으므로 LayoutChanged."""
    with pytest.raises(LayoutChanged):
        textkit.num_before(["판매 부수", "1"], "판매 부수", where="w")


def test_textkit_page_file_reads_ok_page_text(tmp_path: Path) -> None:
    """매니페스트의 ok 쪽이 가리키는 텍스트 파일을 읽는다."""
    bundle = _bundle(
        tmp_path, {"pages": [{"id": "home", "status": "ok", "files": {"text": "t.txt"}}]}
    )
    (bundle.dir / "t.txt").write_text("본문", encoding="utf-8")
    assert textkit.page_file(bundle, "home") == "본문"


def test_textkit_page_file_reads_custom_kind(tmp_path: Path) -> None:
    """kind 를 주면 그 종류 파일을 읽는다."""
    manifest = {"pages": [{"id": "home", "status": "ok", "files": {"snapshot": "s.html"}}]}
    bundle = _bundle(tmp_path, manifest)
    (bundle.dir / "s.html").write_text("<p>x</p>", encoding="utf-8")
    assert textkit.page_file(bundle, "home", "snapshot") == "<p>x</p>"


def test_textkit_page_file_raises_for_unknown_page(tmp_path: Path) -> None:
    """매니페스트에 없는 쪽 id 면 LayoutChanged."""
    bundle = _bundle(tmp_path, {"pages": []})
    with pytest.raises(LayoutChanged, match="home: text 원본 없음"):
        textkit.page_file(bundle, "home")


def test_textkit_page_file_raises_when_page_not_ok(tmp_path: Path) -> None:
    """쪽이 ok 가 아니면(실패한 쪽) 파일이 있어도 LayoutChanged."""
    manifest = {"pages": [{"id": "home", "status": "error", "files": {"text": "t.txt"}}]}
    bundle = _bundle(tmp_path, manifest)
    (bundle.dir / "t.txt").write_text("x", encoding="utf-8")
    with pytest.raises(LayoutChanged):
        textkit.page_file(bundle, "home")


def test_textkit_page_file_raises_when_file_missing(tmp_path: Path) -> None:
    """매니페스트에는 적혔지만 파일이 없으면 LayoutChanged."""
    bundle = _bundle(
        tmp_path, {"pages": [{"id": "home", "status": "ok", "files": {"text": "t.txt"}}]}
    )
    with pytest.raises(LayoutChanged):
        textkit.page_file(bundle, "home")


def test_textkit_page_file_raises_when_kind_missing(tmp_path: Path) -> None:
    """요청한 종류(files 키)가 없으면 LayoutChanged."""
    bundle = _bundle(tmp_path, {"pages": [{"id": "home", "status": "ok", "files": {}}]})
    with pytest.raises(LayoutChanged):
        textkit.page_file(bundle, "home", "download")


def test_textkit_page_file_ignores_malformed_pages(tmp_path: Path) -> None:
    """pages 가 목록이 아니거나 항목이 사전이 아니면 쪽을 찾지 못한 것으로 본다."""
    bundle = _bundle(tmp_path, {"pages": "깨진 값"})
    with pytest.raises(LayoutChanged):
        textkit.page_file(bundle, "home")
    bundle2 = _bundle(tmp_path / "two", {"pages": ["문자열 항목"]})
    with pytest.raises(LayoutChanged):
        textkit.page_file(bundle2, "home")


def test_textkit_metric_builds_numeric_metric(tmp_path: Path) -> None:
    """숫자 값은 value_num 에, ref_date 를 생략하면 관측일이 들어간다."""
    bundle = _bundle(tmp_path, {})
    item = textkit.metric(bundle, "channel.alpha.views", 1234, dims={"kind": "shorts"})
    assert item.value_num == 1234.0
    assert item.value_text is None
    assert item.ref_date == "2026-12-10"
    assert item.dims == {"kind": "shorts"}
    assert item.site == "alpha"
    assert item.obs_date == OBS


def test_textkit_metric_builds_text_metric_and_date_ref(tmp_path: Path) -> None:
    """문자 값은 value_text 에, date 객체 ref_date 는 ISO 문자열이 된다."""
    bundle = _bundle(tmp_path, {})
    item = textkit.metric(
        bundle, "life.alpha.status", "기획 완료", ref_date=datetime.date(2026, 12, 1)
    )
    assert item.value_num is None
    assert item.value_text == "기획 완료"
    assert item.ref_date == "2026-12-01"


def test_textkit_metric_keeps_string_ref_date(tmp_path: Path) -> None:
    """기간 같은 문자열 ref_date 는 그대로 둔다."""
    bundle = _bundle(tmp_path, {})
    item = textkit.metric(bundle, "sales.alpha.total", 5, ref_date="2026-11-11..2026-12-10")
    assert item.ref_date == "2026-11-11..2026-12-10"


@pytest.mark.parametrize(
    "key",
    ["views", "channel.alpha", "channel.alpha.views.x", "other.alpha.views", "channel.Alpha.views"],
)
def test_textkit_metric_rejects_bad_key_shape(tmp_path: Path, key: str) -> None:
    """키 모양이 `<분류>.<사이트>.<이름>` 이 아니면 ValueError."""
    bundle = _bundle(tmp_path, {})
    with pytest.raises(ValueError, match="지표 키 모양이 틀림"):
        textkit.metric(bundle, key, 1)


def test_textkit_metric_rejects_trailing_newline_in_key(tmp_path: Path) -> None:
    """키 끝의 줄바꿈이 검사를 통과하면 안 된다(정규식 $ 함정)."""
    bundle = _bundle(tmp_path, {})
    with pytest.raises(ValueError):
        textkit.metric(bundle, "channel.alpha.views\n", 1)


def test_textkit_metric_rejects_key_of_other_site(tmp_path: Path) -> None:
    """키의 사이트 부분이 원본의 사이트와 다르면 ValueError."""
    bundle = _bundle(tmp_path, {}, site="alpha")
    with pytest.raises(ValueError):
        textkit.metric(bundle, "channel.beta.views", 1)


def test_textkit_metric_copies_dims(tmp_path: Path) -> None:
    """만든 지표의 dims 는 원본 사전과 분리되어 있다(복사본)."""
    bundle = _bundle(tmp_path, {})
    dims = {"a": "1"}
    item = textkit.metric(bundle, "channel.alpha.views", 1, dims=dims)
    dims["a"] = "2"
    assert item.dims == {"a": "1"}
    assert json.loads(json.dumps(item.dims)) == {"a": "1"}
