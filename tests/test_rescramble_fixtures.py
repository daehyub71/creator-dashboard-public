"""rescramble_fixtures 스크립트 단위 테스트. 실데이터는 읽지 않고 지어낸 값만 쓴다."""

import random
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import rescramble_fixtures as rf  # noqa: E402


def _maps(seed: int = 3) -> rf.Maps:
    return rf.Maps(rng=random.Random(seed))


def test_scramble_fixture_text_same_value_same_digits_across_commas() -> None:
    maps = _maps()
    out = rf.scramble_fixture_text("조회 1,234 · 전체 1234", maps)
    left, right = re.findall(r"\d[\d,]*", out)
    assert re.fullmatch(r"\d,\d{3}", left)
    assert left.replace(",", "") == right


def test_scramble_fixture_text_keeps_protected_shapes() -> None:
    text = "2026.12.09. 12월 9일 000-000000-00000 other_account_3 example_2 2601"
    assert rf.scramble_fixture_text(text, _maps()) == text


def test_scramble_fixture_text_keeps_digits_glued_to_identifiers() -> None:
    text = "파일 post_01 · 쪽 deposit_p2 · ref=e5"
    assert rf.scramble_fixture_text(text, _maps()) == text


def test_scramble_fixture_text_keeps_time_format() -> None:
    out = rf.scramble_fixture_text("평균 시청 1:02:33 · 갱신 13:53", _maps())
    assert re.fullmatch(r"평균 시청 \d:[0-5]\d:[0-5]\d · 갱신 \d{1,2}:[0-5]\d", out)


def test_scramble_fixture_text_uses_one_mapping_per_value() -> None:
    maps = _maps()
    first = rf.scramble_fixture_text("값 98765", maps)
    second = rf.scramble_fixture_text("다른 파일 98765", maps)
    assert first.split(" ")[1] == second.split(" ")[2]


def test_scramble_test_text_decimal_zero_matches_integer() -> None:
    maps = _maps()
    integer = rf.scramble_fixture_text("값 948", maps)
    decimal, _ = rf.scramble_test_text("v = 948.0", maps)
    new_integer = integer.split(" ")[1]
    assert decimal == f"v = {new_integer}.0"


def test_redact_fixture_ids_then_test_literal_uses_same_fake() -> None:
    maps = _maps()
    fixture = rf.redact_fixture_ids("핸들 @AbCd12 끝", maps)
    fake = maps.ids["handle:AbCd12"]
    assert fixture == f"핸들 @{fake} 끝"
    test_text, count = rf._replace_id_literals('handle = "@AbCd12"', maps.ids)
    assert test_text == f'handle = "@{fake}"'
    assert count == 1


def test_scramble_test_text_one_digit_literal_only_inside_quotes() -> None:
    maps = _maps()
    maps.nums["507"] = "517"
    maps.nums["12"] = "99"
    maps.nums["1"] = "5"
    out, count = rf.scramble_test_text('x = 12 + 507 + 1 + "1"', maps)
    assert out == 'x = 12 + 517 + 1 + "5"'
    assert count == 2


def test_scramble_test_text_keeps_dates_even_if_number_is_known() -> None:
    maps = _maps()
    maps.nums["2026"] = "1111"
    out, count = rf.scramble_test_text('d = "2026-12-09"', maps)
    assert out == 'd = "2026-12-09"'
    assert count == 0


def test_scramble_test_text_keeps_http_and_encoding_literals() -> None:
    maps = _maps()
    maps.nums["200"] = "791"
    maps.nums["8"] = "7"
    text = 'status=200 enc="utf-8"'
    out, count = rf.scramble_test_text(text, maps)
    assert out == text
    assert count == 0


def test_scramble_fixture_text_keeps_iso_datetimes_whole() -> None:
    text = '{"a": "2026-12-10T10:34:51+09:00", "b": "2026-12-10T10:34:51.5Z", "n": 3}'
    out = rf.scramble_fixture_text(text, _maps())
    assert '"2026-12-10T10:34:51+09:00"' in out
    assert '"2026-12-10T10:34:51.5Z"' in out


def test_scramble_fixture_text_keeps_iso_in_status_fixture() -> None:
    # 저장소 표본 status.json 의 ISO 시각은 모두 그대로 남아야 한다(계수 값은 바뀌어도 된다).
    text = (rf.FIXTURE_DIR / "api" / "status.json").read_text(encoding="utf-8")
    iso_re = r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})?"
    iso = re.findall(iso_re, text)
    assert iso
    out = rf.scramble_fixture_text(text, _maps())
    for value in iso:
        assert value in out
