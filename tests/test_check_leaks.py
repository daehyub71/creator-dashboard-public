"""check_leaks 스크립트 단위 테스트. 실제 `.env` 는 읽지 않는다."""

import json
import subprocess
import sys
import unicodedata
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import check_leaks  # noqa: E402


@pytest.fixture
def no_allowlist(monkeypatch: pytest.MonkeyPatch) -> None:
    """허용 목록을 비워 example.com 주소도 탐지 대상이 되게 한다."""
    monkeypatch.setattr(check_leaks, "ALLOWED_EMAILS", set())
    monkeypatch.setattr(check_leaks, "ALLOWED_EMAIL_DOMAINS", ())


def test_find_emails_detects_address_outside_allowlist(no_allowlist: None) -> None:
    assert check_leaks.find_emails("연락처 owner@example.com 입니다") == ["owner@example.com"]


@pytest.mark.parametrize(
    "text",
    [
        "x@example.com",
        "y@example.org",
        "noreply@anthropic.com",
        "123+someone@users.noreply.github.com",
    ],
)
def test_find_emails_allows_placeholder_domains(text: str) -> None:
    assert check_leaks.find_emails(text) == []


def test_find_emails_empty_text() -> None:
    assert check_leaks.find_emails("") == []


def test_find_env_values_returns_key_names_only() -> None:
    env = {"API_KEY": "secret-value-123", "SHORT": "abc"}
    text = "config: secret-value-123 and abc"
    assert check_leaks.find_env_values(text, env) == ["API_KEY"]


def test_find_env_values_no_match() -> None:
    env = {"API_KEY": "secret-value-123"}
    assert check_leaks.find_env_values("nothing here", env) == []


def test_find_env_values_empty_env() -> None:
    assert check_leaks.find_env_values("anything", {}) == []


def test_parse_env_handles_comments_quotes_and_blank_lines() -> None:
    text = '# 주석\n\nA=8\nB="hello world"\nC=\'quoted\'\n'
    assert check_leaks.parse_env(text) == {"A": "8", "B": "hello world", "C": "quoted"}


def test_check_file_reports_email_without_value(tmp_path: Path, no_allowlist: None) -> None:
    path = tmp_path / "notes.txt"
    path.write_text("contact owner@example.com", encoding="utf-8")
    problems = check_leaks.check_file(path, tmp_path, {})
    assert len(problems) == 1
    assert "owner@example.com" not in problems[0]


def test_check_file_reports_env_key_without_value(tmp_path: Path) -> None:
    path = tmp_path / "log.txt"
    path.write_text("token=secret-value-123", encoding="utf-8")
    problems = check_leaks.check_file(path, tmp_path, {"API_KEY": "secret-value-123"})
    assert problems == ["log.txt: .env 의 API_KEY 값 발견"]


def test_load_redact_terms_skips_blank_lines_and_comments(tmp_path: Path) -> None:
    terms_file = tmp_path / "redact_terms.txt"
    terms_file.write_text("# 주석\n\n  alpha-term  \nbeta-term\n", encoding="utf-8")
    assert check_leaks.load_redact_terms(terms_file) == ["alpha-term", "beta-term"]


def test_load_redact_terms_missing_file_is_empty(tmp_path: Path) -> None:
    assert check_leaks.load_redact_terms(tmp_path / "absent.txt") == []


def test_check_file_reports_redact_term_line_without_term(tmp_path: Path) -> None:
    path = tmp_path / "notes.txt"
    path.write_text("첫 줄\n둘째 줄에 secret-term 이 있다\n", encoding="utf-8")
    problems = check_leaks.check_file(path, tmp_path, {}, ["secret-term"])
    assert problems == ["notes.txt:2: 가림 목록 단어"]
    assert "secret-term" not in problems[0]


def test_check_file_redact_terms_checked_in_site_json(tmp_path: Path) -> None:
    """계정 설정도 이제 허용 목록이 아니다 — 가림 단어가 있으면 잡는다(SPEC D15)."""
    folder = tmp_path / "sites" / "demo"
    folder.mkdir(parents=True)
    path = folder / "site.json"
    path.write_text('{"handle": "secret-term"}', encoding="utf-8")
    assert check_leaks.check_file(path, tmp_path, {}, ["secret-term"]) == [
        "sites/demo/site.json:1: 가림 목록 단어"
    ]


def test_find_site_var_hits_returns_label_only() -> None:
    values = [("youtube.channel_id", "dummy-channel-7"), ("wikidocs.book_1", "77001")]
    assert check_leaks.find_site_var_hits("a dummy-channel-7 b", values) == ["youtube.channel_id"]
    assert check_leaks.find_site_var_hits("nothing here", values) == []


def test_load_site_var_values_reads_pairs_and_skips_short(tmp_path: Path) -> None:
    path = tmp_path / "site_vars.json"
    path.write_text(
        json.dumps({"demo": {"long_name": "dummy-value-8", "short": "ab"}}), encoding="utf-8"
    )
    assert check_leaks.load_site_var_values(path) == [("demo.long_name", "dummy-value-8")]


def test_load_site_var_values_missing_file_is_empty(tmp_path: Path) -> None:
    assert check_leaks.load_site_var_values(tmp_path / "none.json") == []


def test_check_file_reports_site_var_value_without_value(tmp_path: Path) -> None:
    path = tmp_path / "notes.txt"
    path.write_text("x dummy-value-8 y", encoding="utf-8")
    problems = check_leaks.check_file(
        path, tmp_path, {}, site_values=[("demo.long_name", "dummy-value-8")]
    )
    assert len(problems) == 1
    assert "demo.long_name" in problems[0]
    assert "dummy-value-1" not in problems[0]


def test_check_file_site_var_checked_in_docs_and_readme(tmp_path: Path) -> None:
    # 사이트 변수 실제 값은 문서 · README · CLAUDE.md 에서도 잡는다(허용 목록 없음).
    values = [("demo.long_name", "dummy-value-8")]
    for rel in ("docs/SPEC.md", "docs/TASKS.md", "README.md", "README_KO.md", "CLAUDE.md"):
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("dummy-value-8", encoding="utf-8")
        problems = check_leaks.check_file(path, tmp_path, {}, site_values=values)
        assert problems == [
            f"{rel}: 로컬 사이트 변수 demo.long_name 의 실제 값 발견 (값은 출력하지 않음)"
        ]


def test_check_file_site_var_digits_in_docs_flagged(tmp_path: Path) -> None:
    # 숫자만 있는 사이트 변수(위키독스 책 번호)도 문서에서 잡는다.
    path = tmp_path / "docs" / "SPEC.md"
    path.parent.mkdir(parents=True)
    path.write_text("| `wikidocs` | 책 3권(12345 · 23456) |", encoding="utf-8")
    values = [("wikidocs.book_1", "12345")]
    problems = check_leaks.check_file(path, tmp_path, {}, site_values=values)
    assert problems == [
        "docs/SPEC.md: 로컬 사이트 변수 wikidocs.book_1 의 실제 값 발견 (값은 출력하지 않음)"
    ]


def test_check_file_redact_terms_skip_allowlisted_docs(tmp_path: Path) -> None:
    folder = tmp_path / "docs"
    folder.mkdir()
    path = folder / "SPEC.md"
    path.write_text("계정 secret-term 언급", encoding="utf-8")
    assert check_leaks.check_file(path, tmp_path, {}, ["secret-term"]) == []


def test_check_file_redact_terms_still_checked_outside_allowlist(tmp_path: Path) -> None:
    path = tmp_path / "tests" / "sample.txt"
    path.parent.mkdir()
    path.write_text("secret-term", encoding="utf-8")
    problems = check_leaks.check_file(path, tmp_path, {}, ["secret-term"])
    assert problems == ["tests/sample.txt:1: 가림 목록 단어"]


def test_check_file_reports_oversized_file(tmp_path: Path) -> None:
    path = tmp_path / "big.bin"
    path.write_bytes(b"\x00" * (2 * 1024 * 1024 + 1))
    problems = check_leaks.check_file(path, tmp_path, {})
    assert any("2MB" in problem for problem in problems)


def test_check_file_allows_large_png_in_docs_images(tmp_path: Path) -> None:
    image_dir = tmp_path / "docs" / "images"
    image_dir.mkdir(parents=True)
    path = image_dir / "big.png"
    path.write_bytes(b"\x89PNG" + b"\x00" * (2 * 1024 * 1024 + 1))
    assert check_leaks.check_file(path, tmp_path, {}) == []


def test_check_file_skips_binary_content(tmp_path: Path) -> None:
    path = tmp_path / "data.bin"
    path.write_bytes(b"\xff\xfe\x00owner@example.com")
    assert check_leaks.check_file(path, tmp_path, {}) == []


def _write_json(path: Path, data: object) -> None:
    """테스트용 JSON 파일을 만든다(부모 폴더 포함)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


@pytest.fixture
def raw_tree(tmp_path: Path) -> Path:
    """가짜 식별자로 채운 원본 폴더. 실제 ~/.cache 는 읽지 않는다."""
    raw = tmp_path / "raw"
    day = raw / "2026-01-01"
    _write_json(
        day / "instagram" / "posts.json",
        [
            {"href": "/fakeacct/reel/FAKEPOST901/", "id": "8"},
            {"href": "/p/FAKEPOST902/", "id": "4"},
        ],
    )
    _write_json(
        day / "youtube" / "api" / "channels.json",
        {"body": {"items": [{"id": "UCFAKECHANNELTESTID0000"}]}},
    )
    _write_json(
        day / "youtube" / "api" / "uploads_p1.json",
        {"body": {"items": [{"contentDetails": {"videoId": "FAKEVIDEO01"}}]}},
    )
    _write_json(
        day / "youtube" / "api" / "an_videos.json",
        {
            "body": {
                "columnHeaders": [{"name": "video"}, {"name": "views"}],
                "rows": [["FAKEVIDEO02", "4"]],
            }
        },
    )
    return raw


def test_load_real_ids_collects_posts_videos_and_channel(raw_tree: Path) -> None:
    ids = check_leaks.load_real_ids(raw_tree)
    assert {"FAKEPOST901", "FAKEPOST902"} <= ids
    assert {"FAKEVIDEO01", "FAKEVIDEO02"} <= ids
    assert "UCFAKECHANNELTESTID0000" in ids


def test_load_real_ids_missing_root_is_empty(tmp_path: Path) -> None:
    assert check_leaks.load_real_ids(tmp_path / "absent") == set()


def test_check_file_reports_real_id_line_without_value(tmp_path: Path) -> None:
    path = tmp_path / "tests" / "sample.txt"
    path.parent.mkdir()
    path.write_text("첫 줄\nhttps://x.example/watch?v=FAKEVIDEO01\n", encoding="utf-8")
    problems = check_leaks.check_file(path, tmp_path, {}, real_ids={"FAKEVIDEO01"})
    assert problems == ["tests/sample.txt:2: 실제 식별자"]
    assert "FAKEVIDEO01" not in problems[0]


def test_check_file_real_id_allowlisted_docs_skipped(tmp_path: Path) -> None:
    folder = tmp_path / "docs"
    folder.mkdir()
    path = folder / "SPEC.md"
    path.write_text("예시 FAKEPOST901 언급", encoding="utf-8")
    assert check_leaks.check_file(path, tmp_path, {}, real_ids={"FAKEPOST901"}) == []


def test_main_real_id_check_is_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, raw_tree: Path
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "notes.txt").write_text("code FAKEPOST902 here", encoding="utf-8")
    class Done:
        returncode = 0
        stdout = "notes.txt\n"

    monkeypatch.setattr(check_leaks, "ROOT", repo)
    monkeypatch.setattr(check_leaks, "RAW_ROOT", raw_tree)
    monkeypatch.setattr(check_leaks, "REDACT_TERMS_FILE", tmp_path / "none.txt")
    monkeypatch.setattr(check_leaks, "SITE_VARS_FILE", tmp_path / "none.json")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: Done())
    # 본인 공개 콘텐츠 식별자는 표본에 있어도 된다(12-10 사용자 결정) — main 은 검사 안 함.
    assert check_leaks.main() == 0


def test_find_redact_lines_matches_nfd_body_with_nfc_term() -> None:
    nfd_body = unicodedata.normalize("NFD", "앞 가짜용어테스트 뒤\n다른 줄")
    assert check_leaks.find_redact_lines(nfd_body, ["가짜용어테스트"]) == [1]


def test_find_site_var_hits_matches_nfd_body() -> None:
    values = [("youtube.channel_name", "가짜채널이름")]
    nfd_body = unicodedata.normalize("NFD", "본문 가짜채널이름")
    assert check_leaks.find_site_var_hits(nfd_body, values) == ["youtube.channel_name"]


def test_check_file_reports_unredacted_instagram_account_without_name(tmp_path: Path) -> None:
    path = tmp_path / "tests" / "fixtures" / "instagram" / "post_x.txt"
    path.parent.mkdir(parents=True)
    path.write_text("가짜계정E님 외 83명이 좋아합니다\n", encoding="utf-8")
    problems = check_leaks.check_file(path, tmp_path, {})
    assert len(problems) == 1
    assert "post_x.txt" in problems[0]
    assert "가짜계정E" not in problems[0]


def test_check_file_accepts_redacted_instagram_accounts(tmp_path: Path) -> None:
    path = tmp_path / "instagram" / "post_y.txt"
    path.parent.mkdir(parents=True)
    path.write_text(
        'other_account_3님 외 83명이 좋아합니다\nbutton "REDACTED님" [ref=e1]\n',
        encoding="utf-8",
    )
    assert check_leaks.check_file(path, tmp_path, {}) == []


def test_check_file_ignores_account_shape_outside_instagram(tmp_path: Path) -> None:
    path = tmp_path / "notes" / "memo.txt"
    path.parent.mkdir(parents=True)
    path.write_text("가짜계정F님 외 83명이 좋아합니다\n", encoding="utf-8")
    assert check_leaks.check_file(path, tmp_path, {}) == []


def test_find_bank_cell_problems_fake_values_pass() -> None:
    text = "\n\n가짜은행\n\n000-000000-00000\n\n홍길동\n"
    assert check_leaks.find_bank_cell_problems(text) == 0


def test_find_bank_cell_problems_counts_real_looking_triplet() -> None:
    text = "\n\n가나은행\n\n1234567890123\n\n나가다\n"
    assert check_leaks.find_bank_cell_problems(text) == 1


def test_find_real_channel_urls_accepts_examples_only() -> None:
    text = "https://www.youtube.com/channel/UCfakeSubscriber01 https://www.youtube.com/channel/UCexample02"
    assert check_leaks.find_real_channel_urls(text) == 0
    assert check_leaks.find_real_channel_urls("https://www.youtube.com/channel/" "UCabc123xyz") == 1


def test_check_file_reports_bank_triplet_under_fixtures_without_value(tmp_path: Path) -> None:
    path = tmp_path / "tests" / "fixtures" / "bundles" / "jakkawa" / "monthly.txt"
    path.parent.mkdir(parents=True)
    path.write_text("\n\n가나은행\n\n1234567890123\n\n나가다\n", encoding="utf-8")
    problems = check_leaks.check_file(path, tmp_path, {})
    assert len(problems) == 1
    assert "monthly.txt" in problems[0]
    assert "1234567890123" not in problems[0] and "가나은행" not in problems[0]


def test_check_file_reports_real_channel_url_under_youtube_fixtures(tmp_path: Path) -> None:
    path = tmp_path / "tests" / "fixtures" / "youtube" / "dashboard.txt"
    path.parent.mkdir(parents=True)
    path.write_text("https://www.youtube.com/channel/" "UCabc123xyz\n", encoding="utf-8")
    problems = check_leaks.check_file(path, tmp_path, {})
    assert len(problems) == 1
    assert "dashboard.txt" in problems[0]
    assert "UCabc" "123xyz" not in problems[0]


def test_check_file_bank_rule_only_under_fixtures(tmp_path: Path) -> None:
    path = tmp_path / "docs" / "note.txt"
    path.parent.mkdir(parents=True)
    path.write_text("\n\n가나은행\n\n1234567890123\n\n나가다\n", encoding="utf-8")
    assert check_leaks.check_file(path, tmp_path, {}) == []


def test_find_site_var_hits_ignores_github_repo_path() -> None:
    # 깃허브 저장소 경로 안의 계정 이름은 흔적이 아니다(T7-14 결정).
    values = [("instagram.username", "exampleuser")]
    for text in (
        "exampleuser/creator-dashboard",
        "저장소는 비공개(`exampleuser/creator-dashboard`).",
        "https://github.com/exampleuser/creator-dashboard",
        "https://github.com/exampleuser",
    ):
        assert check_leaks.find_site_var_hits(text, values) == [], text


def test_find_site_var_hits_flags_account_outside_repo_path() -> None:
    values = [("instagram.username", "exampleuser")]
    for text in (
        "계정 exampleuser 입니다",
        "@exampleuser",
        "https://www.instagram.com/" "exampleuser/",
        "instagram.com/" "exampleuser",
        "wikidocs.net/book/exampleuser/stats",
        "exampleuser/creator-dashboard 그리고 @exampleuser",
    ):
        assert check_leaks.find_site_var_hits(text, values) == ["instagram.username"], text
