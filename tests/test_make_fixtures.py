"""make_fixtures 스크립트 단위 테스트. 실데이터는 읽지 않고 지어낸 값만 쓴다."""

import random
import re
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import make_fixtures  # noqa: E402

SEED = 7


def test_scramble_digits_keeps_full_date_shapes() -> None:
    text = "2026.12.09. 와 2026-12-09 그리고 2026. 11. 11. 기록"
    out = make_fixtures.scramble_digits(text, SEED)
    assert out.count("2026.12.09.") == 1
    assert "2026-12-09" in out
    assert "2026. 11. 11." in out


def test_scramble_digits_keeps_month_day_and_year_month_code() -> None:
    text = "12월 9일 기준, 연월 코드 2601"
    out = make_fixtures.scramble_digits(text, SEED)
    assert "12월 9일" in out
    assert "2601" in out


def test_scramble_digits_scrambles_clock_time_keeping_format() -> None:
    text = "마지막 갱신 13:53 · 평균 시청 1:02:33"
    for seed in range(50):
        out = make_fixtures.scramble_digits(text, seed)
        assert re.fullmatch(r"마지막 갱신 \d{1,2}:[0-5]\d · 평균 시청 \d:[0-5]\d:[0-5]\d", out)


def test_scramble_digits_can_return_original_digit() -> None:
    # 원래 숫자를 빼지 않으므로 여러 시드에서 원래 숫자(5)도 나온다.
    seen = {make_fixtures.scramble_digits("5", seed) for seed in range(200)}
    assert seen == set("0123456789")


def test_scramble_digits_leading_digit_never_zero_for_multi_digit() -> None:
    for seed in range(300):
        out = make_fixtures.scramble_digits("98765", seed)
        assert len(out) == 5 and out[0] != "0"


def test_scramble_digits_seed_constant_is_gone() -> None:
    assert not hasattr(make_fixtures, "SEED")


def test_new_seed_differs_between_calls() -> None:
    assert make_fixtures.new_seed() != make_fixtures.new_seed()


def test_scramble_digits_keeps_number_shape() -> None:
    text = "구독자 1,234명 · 비율 12.5% · 평균 7.25분"
    out = make_fixtures.scramble_digits(text, SEED)
    assert re.fullmatch(r"구독자 \d,\d{3}명 · 비율 \d\d\.\d% · 평균 \d\.\d\d분", out)


def test_scramble_digits_changes_plain_digits() -> None:
    text = "조회수 98765"
    out = make_fixtures.scramble_digits(text, SEED)
    assert out != text
    assert len(out) == len(text)
    assert all(c.isdigit() for c in out[len("조회수 ") :])


def test_scramble_digits_is_deterministic_for_same_seed() -> None:
    text = "조회 4,321 · 좋아요 87"
    assert make_fixtures.scramble_digits(text, SEED) == make_fixtures.scramble_digits(text, SEED)


def test_scramble_digits_differs_with_other_seed() -> None:
    text = "조회 4,321 · 좋아요 87 · 댓글 9,999"
    assert make_fixtures.scramble_digits(text, 1) != make_fixtures.scramble_digits(text, 2)


def test_redact_emails_replaces_addresses() -> None:
    text = "문의 owner.name+x@example.com 또는 a@example.org"
    out = make_fixtures.redact_emails(text)
    assert out == "문의 user@example.com 또는 user@example.com"


def test_redact_emails_leaves_text_without_address() -> None:
    assert make_fixtures.redact_emails("이메일 없음 @멘션") == "이메일 없음 @멘션"


def test_redact_terms_replaces_exact_matches() -> None:
    out = make_fixtures.redact_terms("채널 Sample Channel 과 sample channel", ["Sample Channel"])
    assert out == "채널 REDACTED 과 sample channel"


def test_redact_terms_longest_first() -> None:
    out = make_fixtures.redact_terms("가나다라", ["가나", "가나다"])
    assert out == "REDACTED라"


def test_redact_terms_empty_list_is_identity() -> None:
    assert make_fixtures.redact_terms("본문 텍스트", []) == "본문 텍스트"


def test_redact_long_titles_replaces_long_plain_line() -> None:
    long_line = "이것은 이십 자가 넘는 긴 한글 제목을 흉내 낸 샘플 문장입니다 가나다"
    text = f"조회수\n{long_line}\n구독자 수"
    out = make_fixtures.redact_long_titles(text)
    assert out == "조회수\n샘플 제목 1\n구독자 수"


def test_redact_long_titles_keeps_short_ui_labels() -> None:
    text = "조회수\n구독자 수\n좋아요"
    assert make_fixtures.redact_long_titles(text) == text


def test_redact_long_titles_quoted_snapshot_text_only() -> None:
    long_title = "가나다라마바사아자차카타파하 가나다라마바사아자차카타파하"
    text = f'  - link "{long_title}" [ref=e5]\n  - button "조회수" [ref=e6]'
    out = make_fixtures.redact_long_titles(text)
    assert out == '  - link "샘플 제목 1" [ref=e5]\n  - button "조회수" [ref=e6]'


def test_redact_long_titles_numbers_per_text() -> None:
    long_a = "가나다라마바사아자차카타파하 가나다라마바사아자차카타파하"
    long_b = "나다라마바사아자차카타파하가 나다라마바사아자차카타파하가"
    out = make_fixtures.redact_long_titles(f"{long_a}\n{long_b}")
    assert out == "샘플 제목 1\n샘플 제목 2"


# 가짜 용어 · 가짜 이름만 쓴다. NFD 는 자모로 쪼갠 맥 방식 글자다.
FAKE_NFC_TERM = "가짜용어테스트"
FAKE_NFD_BODY = unicodedata.normalize("NFD", "본문 가짜용어테스트 끝")


def test_redact_terms_catches_nfd_body_with_nfc_term() -> None:
    out = make_fixtures.redact_terms(FAKE_NFD_BODY, [FAKE_NFC_TERM])
    assert FAKE_NFC_TERM not in make_fixtures.nfc(out)
    assert "REDACTED" in out


def test_redact_terms_nfd_term_matches_nfc_body() -> None:
    nfd_term = unicodedata.normalize("NFD", FAKE_NFC_TERM)
    out = make_fixtures.redact_terms(f"앞 {FAKE_NFC_TERM} 뒤", [nfd_term])
    assert out == "앞 REDACTED 뒤"


def test_redact_accounts_replaces_likes_shape_and_keeps_suffix() -> None:
    mapping: dict[str, int] = {}
    out = make_fixtures.redact_accounts("가짜계정A님 외 83명이 좋아합니다", mapping)
    assert out == "other_account_1님 외 83명이 좋아합니다"


def test_redact_accounts_replaces_button_shape() -> None:
    mapping: dict[str, int] = {}
    out = make_fixtures.redact_accounts('button "가짜계정B님" [ref=e1]', mapping)
    assert out == 'button "other_account_1님" [ref=e1]'


def test_redact_accounts_same_name_same_number_across_calls() -> None:
    mapping: dict[str, int] = {}
    first = make_fixtures.redact_accounts("가짜계정A님 외 2명이 좋아합니다", mapping)
    second = make_fixtures.redact_accounts('button "가짜계정A님" [ref=e2]', mapping)
    other = make_fixtures.redact_accounts("가짜계정C님 외 3명이 좋아합니다", mapping)
    assert first == "other_account_1님 외 2명이 좋아합니다"
    assert second == 'button "other_account_1님" [ref=e2]'
    assert other == "other_account_2님 외 3명이 좋아합니다"


def test_redact_accounts_leaves_already_redacted_names() -> None:
    mapping: dict[str, int] = {}
    text = 'other_account_12님 외 7명이 좋아합니다\nbutton "REDACTED님" [ref=e3]'
    assert make_fixtures.redact_accounts(text, mapping) == text
    assert mapping == {}


def test_transform_keeps_other_account_number_after_scramble() -> None:
    out = make_fixtures.transform("가짜계정D님 외 9명이 좋아합니다", [], {})
    assert out.startswith("other_account_1님 외 ")


def test_redact_bank_cells_txt_replaces_bank_account_holder() -> None:
    text = "\n\n가나은행\n\n1234567890123\n\n나가다\n\n다른칸"
    out = make_fixtures.redact_bank_cells(text)
    assert out.split("\n") == [
        "",
        "",
        make_fixtures.FAKE_BANK,
        "",
        make_fixtures.FAKE_ACCOUNT,
        "",
        make_fixtures.FAKE_HOLDER,
        "",
        "다른칸",
    ]


def test_redact_bank_cells_snap_quoted_keeps_shape() -> None:
    text = '  aaaa "가나은행"\n  aaaa "1234567890123" [ref=e1]\n  aaaa "나가다"'
    out = make_fixtures.redact_bank_cells(text)
    assert out == (
        f'  aaaa "{make_fixtures.FAKE_BANK}"\n'
        f'  aaaa "{make_fixtures.FAKE_ACCOUNT}" [ref=e1]\n'
        f'  aaaa "{make_fixtures.FAKE_HOLDER}"'
    )


def test_redact_bank_cells_ignores_number_without_hangul_neighbors() -> None:
    text = "9999999999999\n\n1234567890123\n\n5"
    assert make_fixtures.redact_bank_cells(text) == text


def test_redact_subscribers_txt_name_lines_and_channel_numbering() -> None:
    text = "\n".join(
        [
            "최근 구독자 수",
            "지난 28일",
            "fakechannel [가가가]",
            "1만명",
            "fakeperson",
            "2명",
        ]
    )
    out = make_fixtures.redact_subscribers(text).split("\n")
    assert out[2] == "[구독자 1]"
    assert out[4] == "[구독자 2]"
    assert out[1] == "지난 28일"


def test_redact_subscribers_snap_url_and_name_share_number() -> None:
    text = "\n".join(
        [
            'text "최근 구독자 수"',
            '  anchor [loc=href:https://www.youtube.com/channel/UCfake00001, url=https://www.youtube.com/channel/UCfake00001]',
            '  text "fakechannel [가가가]"',
            '  anchor [loc=href:https://www.youtube.com/channel/UCfake00002, url=https://www.youtube.com/channel/UCfake00002]',
            '  text "fakeperson"',
            '  anchor [loc=href:https://www.youtube.com/channel/UCfake00001, url=https://www.youtube.com/channel/UCfake00001]',
        ]
    )
    out = make_fixtures.redact_subscribers(text).split("\n")
    assert "UCfakeSubscriber01" in out[1] and "UCabc123xyz" not in out[1]
    assert '"[구독자 1]"' in out[2]
    assert "UCfakeSubscriber02" in out[3] and "UCdef456uvw" not in out[3]
    assert '"[구독자 2]"' in out[4]
    assert "UCfakeSubscriber01" in out[5]


def test_redact_subscribers_leaves_text_outside_block() -> None:
    text = "fakechannel [가가가]\n최근 구독자 수" + "\n" * 28 + "다른 블록 fakeperson"
    out = make_fixtures.redact_subscribers(text).split("\n")
    assert out[0] == "fakechannel [가가가]"
    assert out[-1].endswith("fakeperson")


def test_redact_accounts_profile_link_and_text_share_placeholder() -> None:
    text = (
        'link [ref=e9, loc=href:/fakehandle1/, url=https://www.instagram.com/' 'fakehandle1/]\n'
        '  text "fakehandle1"'
    )
    mapping: dict[str, int] = {}
    out = make_fixtures.redact_accounts(text, mapping)
    assert out == (
        'link [ref=e9, loc=href:/other_account_1/, url=https://www.instagram.com/'
        'other_account_1/]\n'
        '  text "other_account_1"'
    )
    assert mapping == {"fakehandle1": 1}


def test_transform_bank_cells_keep_fake_zeros_after_scramble() -> None:
    text = 'aaaa "가나은행"\naaaa "1234567890123"\naaaa "나가다"'
    out = make_fixtures.transform(text, [], {})
    assert make_fixtures.FAKE_ACCOUNT in out
    assert make_fixtures.FAKE_HOLDER in out


def test_redact_identifiers_replaces_mixed_case_token_same_length() -> None:
    mapping: dict[str, str] = {}
    rng = random.Random(SEED)
    out = make_fixtures.redact_identifiers("링크 DgsNMr1A2dA 끝", mapping, rng)
    assert "DgsNMr1A2dA" not in out
    fake = mapping["DgsNMr1A2dA"]
    assert fake.startswith("FAKE") and len(fake) == len("DgsNMr1A2dA")
    assert out == f"링크 {fake} 끝"


def test_redact_identifiers_keeps_domains_and_fake_tokens() -> None:
    mapping: dict[str, str] = {}
    rng = random.Random(SEED)
    text = "https://www.jobkorea.co.kr/FAKEabc12X UCfakeSubscriber01 user@example.com"
    assert make_fixtures.redact_identifiers(text, mapping, rng) == text
    assert mapping == {}


def test_redact_identifiers_handles_and_pairs() -> None:
    mapping: dict[str, str] = {}
    rng = random.Random(SEED)
    out = make_fixtures.redact_identifiers("@AbCd12 그리고 Xyz9Q@QwE7r", mapping, rng)
    # 쌍을 먼저 바꾸므로 쌍이 example_1, 핸들이 example_2 를 받는다.
    assert out == "@example_2 그리고 example_1"


def test_redact_identifiers_same_value_same_fake_across_calls() -> None:
    mapping: dict[str, str] = {}
    rng = random.Random(SEED)
    first = make_fixtures.redact_identifiers("aB3dEfGhIj", mapping, rng)
    second = make_fixtures.redact_identifiers("x aB3dEfGhIj y", mapping, rng)
    assert second == f"x {first} y"


def test_scramble_digits_keeps_iso_datetimes_whole() -> None:
    # 시각의 시 · 분 · 초 · 시차가 숫자 섞기에서 깨지면 안 된다(ISO 시각 전체가 보호 모양).
    isos = [
        "2026-12-10T10:34:51+09:00",
        "2026-12-10T10:34:51Z",
        "2026-12-10T10:34:51.123456+09:00",
        "2026-12-10T10:34",
    ]
    text = "\n".join(f'"ts": "{iso}"' for iso in isos)
    out = make_fixtures.scramble_digits(text, SEED)
    for iso in isos:
        assert f'"{iso}"' in out
