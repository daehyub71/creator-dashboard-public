"""export_public 스크립트 단위 테스트.

임시 git 저장소 · 임시 DB · 임시 가림 목록만 쓴다(실제 값 금지).
"""

import json
import subprocess
import sys
import unicodedata
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import export_public  # noqa: E402

from collector.config import Paths  # noqa: E402
from collector.db import connect  # noqa: E402

FAKE_VIDEO = "가나다라 영상제목"
FAKE_BOOK = "마바사아 책제목입니다"
FAKE_WIKI_BOOK = "자차카타 위키책"
FAKE_TERM = "파하거너 가림단어"
FAKE_QUOTED = '따옴 "표" 제목입니다'


def _git_repo(repo: Path, files: dict[str, str | bytes]) -> None:
    """임시 저장소를 만들고 파일을 스테이징한다."""
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    for rel, content in files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "init"],
        cwd=repo,
        check=True,
    )


def _insert(conn: object, site: str, key: str, dims: str, text: str) -> None:
    """metrics 한 줄을 넣는다. 날짜와 값은 가짜다."""
    conn.execute(  # type: ignore[attr-defined]
        "INSERT INTO metrics (obs_date, ref_date, site, key, dims, value_num, value_text, "
        "extractor_version, run_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        ("2026-01-01", "2026-01-01", site, key, dims, None, text, 1, 1),
    )


@pytest.fixture
def paths(tmp_path: Path) -> Paths:
    """임시 데이터 뿌리 + 가짜 DB · 가림 목록 · 사이트 변수."""
    home = tmp_path / "home"
    result = Paths.at(home)
    conn = connect(result.db)
    _insert(conn, "youtube", "channel.youtube.video_title", '{"video":"AAAAAAAAAAA"}', FAKE_VIDEO)
    _insert(conn, "instagram", "channel.instagram.media_ref", '{"post":"p1"}', FAKE_QUOTED)
    book_dims = '{"book":"' + FAKE_BOOK + '","entry":"e1"}'
    _insert(conn, "bookk", "sales.bookk.revenue_krw", book_dims, "1")
    _insert(conn, "wikidocs", "channel.wikidocs.top_page_views", '{"book":"10001"}', FAKE_WIKI_BOOK)
    _insert(conn, "wikidocs", "channel.wikidocs.top_page_views", '{"page":"페이지제목하나"}', "1")
    _insert(conn, "naver_blog", "channel.naver_blog.post_pv", '{"title":"글제목하나입니다"}', "1")
    _insert(conn, "adpost", "sales.adpost.clicks", '{"media":"매체이름입니다"}', "1")
    _insert(conn, "bookk", "sales.bookk.units", '{"entry":"e2"}', "짧음")  # 4글자 미만 — 뺀다
    conn.commit()
    conn.close()
    home.mkdir(exist_ok=True)
    (home / "redact_terms.txt").write_text(f"# 주석\n{FAKE_TERM}\n", encoding="utf-8")
    (home / "site_vars.json").write_text(
        json.dumps({"youtube": {"channel_id": "UCfakechannel123"}}, ensure_ascii=False),
        encoding="utf-8",
    )
    return result


def test_select_files_excludes_docs_and_unreferenced_images(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _git_repo(
        repo,
        {
            "CLAUDE.md": "x",
            "docs/TASKS.md": "x",
            "docs/SPEC.md": "본문",
            "docs/images/prompts/a.txt": "프롬프트",
            "docs/images/unused.png": b"\x89PNG",
            "scripts/app.py": "print(1)\n",
            "random_root.py": "x = 1\n",
        },
    )
    selected = export_public.select_files(repo)
    assert "CLAUDE.md" not in selected
    assert "docs/TASKS.md" not in selected
    assert "docs/images/unused.png" not in selected
    assert "docs/images/prompts/a.txt" not in selected
    assert "docs/SPEC.md" in selected
    assert "scripts/app.py" in selected
    assert "random_root.py" not in selected  # 포함 규칙 밖


def test_select_files_keeps_image_referenced_by_included_doc(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _git_repo(
        repo,
        {
            "README.md": "![그림](docs/images/shot.png)\n",
            "docs/SPEC.md": "![그림](images/shot.png)\n",
            "docs/MEASURE.md": "![그림](images/only.png)\n",
            "docs/images/shot.png": b"\x89PNG",
            "docs/images/only.png": b"\x89PNG",
        },
    )
    selected = export_public.select_files(repo)
    assert "docs/images/shot.png" in selected
    assert "docs/images/only.png" not in selected


def test_build_table_skips_short_values_and_numbers_per_kind() -> None:
    table, counts = export_public.build_table(
        {"영상 제목": ["가나다라", "짧다"], "가림": ["파하거너 가림"]}
    )
    assert table["가나다라"] == "[영상 제목 1]"
    assert "짧다" not in table
    assert table["파하거너 가림"] == "[가림 1]"
    assert counts["영상 제목"] == 1
    assert counts["가림"] == 1


def test_build_table_adds_json_escape_forms() -> None:
    table, _ = export_public.build_table({"글 제목": [FAKE_QUOTED]})
    assert table[FAKE_QUOTED] == "[글 제목 1]"
    escaped = json.dumps(FAKE_QUOTED)[1:-1]  # \uXXXX · \" 모양
    assert escaped in table
    assert table[escaped] == "[글 제목 1]"


def test_redact_text_longest_first_avoids_partial_overlap() -> None:
    table, _ = export_public.build_table({"영상 제목": ["가나다라마바", "가나다라"]})
    text = "x 가나다라마바 y 가나다라 z"
    expected = f"x {table['가나다라마바']} y {table['가나다라']} z"
    assert export_public.redact_text(text, table) == expected
    assert table["가나다라마바"] != table["가나다라"]


def test_collect_values_uses_db_terms_and_site_vars(paths: Paths) -> None:
    values = export_public.collect_values(paths)
    assert FAKE_VIDEO in values["영상 제목"]
    assert FAKE_QUOTED in values["게시물"]
    assert FAKE_BOOK in values["책"]
    assert FAKE_WIKI_BOOK not in values["책"]  # 위키독스 책은 예시 번호라 뺀다
    assert "페이지제목하나" in values["페이지 제목"]
    assert "글제목하나입니다" in values["글 제목"]
    assert "매체이름입니다" in values["매체"]
    assert FAKE_TERM in values["가림"]
    assert "UCfakechannel123" in values["계정 식별자"]
    assert "짧음" not in values["책"]


def test_find_traces_reports_kind_file_and_count(tmp_path: Path) -> None:
    table, _ = export_public.build_table({"가림": [FAKE_TERM]})
    (tmp_path / "leak.py").write_text(f"a = '{FAKE_TERM}'\n{FAKE_TERM}\n", encoding="utf-8")
    (tmp_path / "clean.py").write_text("b = 1\n", encoding="utf-8")
    traces = export_public.find_traces(tmp_path, table, real_ids=set())
    assert traces == [("가림", "leak.py", 2)]


def test_export_rejects_out_inside_repo(tmp_path: Path, paths: Paths) -> None:
    repo = tmp_path / "repo"
    _git_repo(repo, {"a.py": "x = 1\n"})
    with pytest.raises(export_public.ExportError):
        export_public.export_public(repo, repo / "inside", paths, run_checks=False)


def test_export_rejects_non_empty_out(tmp_path: Path, paths: Paths) -> None:
    repo = tmp_path / "repo"
    _git_repo(repo, {"a.py": "x = 1\n"})
    out = tmp_path / "out"
    out.mkdir()
    (out / "old.txt").write_text("이전", encoding="utf-8")
    with pytest.raises(export_public.ExportError):
        export_public.export_public(repo, out, paths, run_checks=False)


def test_export_end_to_end_without_checks(
    tmp_path: Path, paths: Paths, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "repo"
    _git_repo(
        repo,
        {
            "CLAUDE.md": "비공개",
            "scripts/app.py": f"TITLE = '{FAKE_VIDEO}'\nTERM = '{FAKE_TERM}'\n",
            "tests/fixtures/bundles/v.json": json.dumps({"t": FAKE_QUOTED}),
            "tests/test_app.py": f"def test_x():\n    assert '{FAKE_BOOK}' not in 'x'\n",
        },
    )
    out = tmp_path / "public"
    code = export_public.export_public(repo, out, paths, run_checks=False)
    assert code == 0
    assert not (out / "CLAUDE.md").exists()
    app = (out / "scripts/app.py").read_text(encoding="utf-8")
    assert "[영상 제목 1]" in app
    assert "[가림 1]" in app
    assert FAKE_VIDEO not in app
    data = (out / "tests/fixtures/bundles/v.json").read_text(encoding="utf-8")
    json.loads(data)  # 여전히 올바른 JSON 이어야 한다
    assert "[게시물 1]" in data
    assert FAKE_QUOTED not in data and json.dumps(FAKE_QUOTED)[1:-1] not in data
    printed = capsys.readouterr().out
    assert FAKE_VIDEO not in printed and FAKE_TERM not in printed
    assert "흔적 0" in printed


def test_value_forms_include_nfc_and_nfd() -> None:
    nfc_value = unicodedata.normalize("NFC", FAKE_VIDEO)
    nfd_value = unicodedata.normalize("NFD", FAKE_VIDEO)
    forms = export_public.value_forms(FAKE_VIDEO)
    assert nfc_value in forms
    assert nfd_value in forms


def test_redact_text_replaces_nfd_body_with_placeholder() -> None:
    table, _ = export_public.build_table({"영상 제목": [FAKE_VIDEO]})
    nfd_body = unicodedata.normalize("NFD", f"제목: {FAKE_VIDEO}")
    out = export_public.redact_text(nfd_body, table)
    assert unicodedata.normalize("NFC", out) == "제목: [영상 제목 1]"


def test_find_traces_catches_nfd_file(tmp_path: Path) -> None:
    table, _ = export_public.build_table({"책": [FAKE_BOOK]})
    nfd_text = unicodedata.normalize("NFD", f"a = '{FAKE_BOOK}'\n")
    (tmp_path / "nfd.txt").write_text(nfd_text, encoding="utf-8")
    traces = export_public.find_traces(tmp_path, table, real_ids=set())
    assert traces == [("책", "nfd.txt", 1)]


def test_build_table_numeric_and_case_insensitive_match() -> None:
    table, _ = export_public.build_table({"영상 제목": ["Abcd 영상 12"]})
    # 원본과 같은 글자는 대응표 자리표시, 숫자만 다른 변형은 따로 번호(같은 변형은 같은 번호)
    text = "x Abcd 영상 12 y abcd 영상 99 z ABCD 영상 99"
    out = export_public.redact_text(text, table)
    assert out == "x [영상 제목 1] y [영상 제목 1-1] z [영상 제목 1-1]"


def test_build_table_skips_digits_only_and_short_letters() -> None:
    table, counts = export_public.build_table({"책": ["2026 12 10", "가 나 다", "2026년 1월"]})
    assert counts["책"] == 0 or "2026 12 10" not in table
    assert "2026 12 10" not in table
    assert "가 나 다" not in table  # 글자 3개 — 4글자 미만
    assert "2026년 1월" not in table  # 숫자 뺀 글자 2개


def test_find_traces_catches_number_changed_value(tmp_path: Path) -> None:
    table, _ = export_public.build_table({"글 제목": ["가나다라 제목 3"]})
    (tmp_path / "x.txt").write_text("가나다라 제목 8\n", encoding="utf-8")
    assert export_public.find_traces(tmp_path, table, real_ids=set()) == [("글 제목", "x.txt", 1)]


def test_shape_fakes_replace_identifiers_consistently() -> None:
    text = (
        "https://www.instagram.com/" "realacct/\n"
        "https://www.instagram.com/" "realacct/p/" "Cabc123XYZ_1/\n"
        "/reel/" "Cabc123XYZ_1/\n"
        "https://youtu.be/" "dQw4w9WgXcQ\n"
        "https://www.youtube.com/watch?v=" "dQw4w9WgXcQ&t=1\n"
        "https://www.youtube.com/channel/" "UCabcdefghijklmnopqrstuv\n"
        "instagram.com/example_account/ instagram.com/REDACTED/\n"
    )
    fakes = export_public.shape_fakes([text])
    out = export_public.apply_shapes(text, fakes)
    assert "realacct" not in out
    assert "Cabc123XYZ_1" not in out
    assert "dQw4w9WgXcQ" not in out
    assert "UCabcdefghijklmnopqrstuv" not in out
    assert "instagram.com/example_account/" in out  # 이미 가짜 — 그대로
    assert "instagram.com/REDACTED/" in out
    # 같은 값 → 같은 가짜 값
    assert out.count(fakes["인스타 게시물 코드"]["Cabc123XYZ_1"]) == 2
    assert len(fakes["유튜브 영상"]["dQw4w9WgXcQ"]) == len("dQw4w9WgXcQ")
    fake_video = fakes["유튜브 영상"]["dQw4w9WgXcQ"]
    assert out.count(fake_video) == 2
    assert fake_video.startswith("FAKEVID")


def test_shape_keeps_instagram_path_words() -> None:
    text = "https://www.instagram.com/explore/tags/x/ https://www.instagram.com/reel/FAKEPOST001/"
    fakes = export_public.shape_fakes([text])
    assert fakes["인스타 계정"] == {}  # explore · reel 은 계정이 아니다


def test_find_traces_flags_real_shapes_but_not_fake_ones(tmp_path: Path) -> None:
    table: dict[str, str] = {}
    (tmp_path / "a.txt").write_text(
        "https://www.instagram.com/" "realacct/\n/p/" "Cabc123XYZ_1/\n"
        "https://youtu.be/FAKEVID0001\nhttps://www.instagram.com/example_account/\n",
        encoding="utf-8",
    )
    traces = export_public.find_traces(tmp_path, table, real_ids=set())
    kinds = {kind: count for kind, _, count in traces}
    assert kinds == {"인스타 계정": 1, "인스타 게시물 코드": 1}


def test_label_spans_are_word_sequences() -> None:
    spans = export_public.label_spans("구독자 수: 1,234")
    assert {"구독자", "수", "구독자 수"} <= spans
    assert "구독자 수: 1,234" not in spans


def test_build_labels_reads_source_strings_not_docstrings(tmp_path: Path) -> None:
    (tmp_path / "collector").mkdir()
    (tmp_path / "collector" / "ui.py").write_text(
        '"""독스트링 안의 문장 가나다"""\nLABEL = "구독자 수"\n# 주석 라벨 마바\n',
        encoding="utf-8",
    )
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_ui.py").write_text('X = "조회수"\n', encoding="utf-8")
    labels = export_public.build_labels(tmp_path)
    assert "구독자 수" in labels
    assert "조회수" in labels
    assert "가나다" not in labels
    assert "마바" not in labels


def test_js_literals_skip_comments() -> None:
    text = "// 주석 사바\nconst a = '구독자'; /* 블록 아자 */ const b = \"좋아요 수\";"
    assert export_public._js_string_literals(text) == ["구독자", "좋아요 수"]


def test_fixture_korean_keeps_labels_and_replaces_titles(tmp_path: Path) -> None:
    labeler = export_public._Labeler({"구독자 수"})
    line = labeler.redact_text("구독자 수 가나다 라마 3월 2일 #해시태그")
    assert line.startswith("구독자 수 [글 1] ")
    assert "3월" in line and "2일" in line
    assert "가나다" not in line and "해시태그" not in line


def test_fixture_korean_keeps_existing_placeholders() -> None:
    labeler = export_public._Labeler(set())
    text = "[영상 제목 1] 그리고 [글 제목 2] 본문"
    out = labeler.redact_text(text)
    assert out.startswith("[영상 제목 1] ")
    assert "[글 제목 2]" in out
    assert "본문" not in out


def test_finance_hits_flags_real_values_only(tmp_path: Path) -> None:
    text = '{"예금주": "[글 1]", "은행": "국민은행", "계좌": "{계좌}"}'
    assert export_public.finance_hits(tmp_path / "a.json", text) == 1
    csv_text = "예금주,은행,금액\n[글 1],REDACTED,10\n실명,[글 2],20\n"
    assert export_public.finance_hits(tmp_path / "a.csv", csv_text) == 1


def test_warn_uncommitted_counts_changes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "repo"
    _git_repo(repo, {"a.py": "x = 1\n"})
    assert export_public.warn_uncommitted(repo) == 0
    (repo / "a.py").write_text("x = 2\n", encoding="utf-8")
    assert export_public.warn_uncommitted(repo) == 1
    assert "커밋 안 된 변경 1건" in capsys.readouterr().out


def test_export_uses_head_content_not_worktree(tmp_path: Path, paths: Paths) -> None:
    repo = tmp_path / "repo"
    _git_repo(repo, {"scripts/a.py": "x = 1\n"})
    (repo / "scripts" / "a.py").write_text("x = 2\n", encoding="utf-8")
    (repo / "scripts" / "new.py").write_text("y = 1\n", encoding="utf-8")  # 추적 안 됨
    out = tmp_path / "public"
    assert export_public.export_public(repo, out, paths, run_checks=False) == 0
    assert (out / "scripts" / "a.py").read_text(encoding="utf-8") == "x = 1\n"
    assert not (out / "scripts" / "new.py").exists()


def test_fake_prefixed_identifiers_are_not_replaced() -> None:
    text = "https://www.instagram.com/REDACTED/p/FAKE001/ https://youtu.be/FAKEVID0001"
    fakes = export_public.shape_fakes([text])
    assert export_public.apply_shapes(text, fakes) == text


def test_shape_fakes_wikidocs_numbers_keep_length_and_skip_examples() -> None:
    text = (
        "https://wikidocs.net/" "654321 https://wikidocs.net/book/10001/stats "
        "https://wikidocs.net/" "10002 wikidocs.net/development\n"
    )
    fakes = export_public.shape_fakes([text])
    out = export_public.apply_shapes(text, fakes)
    fake = fakes["위키독스 주소"]["654321"]
    assert len(fake) == 6 and fake.isdigit() and fake != "654321"
    assert "wikidocs.net/" "654321" not in out
    assert out.count(f"wikidocs.net/{fake}") == 1
    assert "wikidocs.net/book/10001/stats" in out  # 예시 번호는 제외
    assert "wikidocs.net/10002" in out
    assert "wikidocs.net/development" in out


def test_shape_fakes_hex_ids_keep_length() -> None:
    real = "0a1B2c3D" "4e5F6a7b"  # 16자 16진 객체 ID
    text = f"https://www.bookk.co.kr/?loc=href:{real}&x=1\n"
    fakes = export_public.shape_fakes([text])
    out = export_public.apply_shapes(text, fakes)
    fake = fakes["16진 ID"][real]
    assert len(fake) == 16
    assert all(char in "fa00000000000001" for char in fake)
    assert real not in out
    assert out.count(fake) == 1


def test_shape_hex_rule_ignores_plain_digit_runs() -> None:
    fakes = export_public.shape_fakes(["code 1234567890123456789 end"])
    assert fakes["16진 ID"] == {}


def test_find_traces_flags_wikidocs_and_hex_but_not_fake_values(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text(
        "wikidocs.net/" "654321\nwikidocs.net/book/10001/stats\nwikidocs.net/" "912345\n"
        "loc=href:0a1b2c3d" "4e5f6a7b\nloc=href:fa00000000" "000001\n",
        encoding="utf-8",
    )
    traces = export_public.find_traces(
        tmp_path, {}, real_ids=set(), fake_values=frozenset({"912345", "fa00000000" "000001"})
    )
    kinds = {kind: count for kind, _, count in traces}
    assert kinds == {"위키독스 주소": 1, "16진 ID": 1}


def test_find_traces_finance_only_in_fixture_data(tmp_path: Path) -> None:
    # 금융 칸 검사는 표본 데이터(tests/fixtures/)에만 적용한다. 코드의 규칙 정의 줄은 잡지 않는다.
    fixture = tmp_path / "tests" / "fixtures" / "bank.txt"
    fixture.parent.mkdir(parents=True)
    fixture.write_text("예금주: 가나다라\n", encoding="utf-8")
    code = tmp_path / "scripts" / "rule.py"
    code.parent.mkdir(parents=True)
    code.write_text('FINANCE = r"예금주: 가나다라"\n', encoding="utf-8")
    traces = export_public.find_traces(tmp_path, {}, real_ids=set())
    assert ("금융 칸", "tests/fixtures/bank.txt", 1) in traces
    assert not any(kind == "금융 칸" and rel.endswith("rule.py") for kind, rel, _ in traces)


def test_build_table_keeps_digits_only_site_var_values_exact() -> None:
    # 위키독스 책 번호처럼 숫자만 있는 계정 식별자는 대응표에 들어가고, 같은 숫자만 찾는다.
    table, counts = export_public.build_table({"계정 식별자": ["12345", "23456", "34567"]})
    assert counts["계정 식별자"] == 3
    assert table["12345"] == "[계정 식별자 1]"
    assert table["34567"] == "[계정 식별자 3]"
    text = "책 12345 · 23456 · 12346 · 112345"
    assert export_public.redact_text(text, table) == (
        "책 [계정 식별자 1] · [계정 식별자 2] · 12346 · 112345"
    )


def test_redact_tree_replaces_site_var_digits_in_docs_and_readme(tmp_path: Path) -> None:
    # 사본의 문서 · README 도 숫자 사이트 변수가 자리표시로 바뀌고 흔적 검사에 남지 않는다.
    table, _ = export_public.build_table({"계정 식별자": ["12345", "23456"]})
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "SPEC.md").write_text("책 12345 · 23456", encoding="utf-8")
    (tmp_path / "README.md").write_text("책 23456", encoding="utf-8")
    export_public._redact_tree(tmp_path, table)
    assert (tmp_path / "docs" / "SPEC.md").read_text(encoding="utf-8") == (
        "책 [계정 식별자 1] · [계정 식별자 2]"
    )
    assert (tmp_path / "README.md").read_text(encoding="utf-8") == "책 [계정 식별자 2]"
    assert export_public.find_traces(tmp_path, table, real_ids=set()) == []


def test_redact_text_keeps_github_repo_path_but_redacts_other_account_uses() -> None:
    # 깃허브 저장소 경로(<계정>/<저장소>) 안은 그대로 두고, 그 밖의 계정 이름은 가린다(T7-14).
    table, _ = export_public.build_table({"계정 식별자": ["exampleuser"]})
    text = "see exampleuser/creator-dashboard and @exampleuser and instagram.com/" "exampleuser/"
    out = export_public.redact_text(text, table)
    assert out == (
        "see exampleuser/creator-dashboard and @[계정 식별자 1] and "
        "instagram.com/" "[계정 식별자 1]/"
    )


def test_find_traces_ignores_github_repo_path_only(tmp_path: Path) -> None:
    table, _ = export_public.build_table({"계정 식별자": ["exampleuser"]})
    (tmp_path / "README.md").write_text(
        "https://github.com/exampleuser/creator-dashboard\n", encoding="utf-8"
    )
    (tmp_path / "docs.md").write_text("계정 exampleuser\n", encoding="utf-8")
    traces = export_public.find_traces(tmp_path, table, real_ids=set())
    assert traces == [("계정 식별자", "docs.md", 1)]
