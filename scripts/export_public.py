"""공개 저장소에 올릴 깨끗한 사본을 만든다 (SPEC D15 · N7, 작업 T7-3 · T7-4 · T7-11).

절차: ① 커밋된 파일(HEAD) 중 포함 규칙에 맞는 것만 복사 → ② 본인 콘텐츠 글자를 자리표시로 바꿈
(숫자 · 대소문자 무시) → ③ 주소 속 식별자 모양 교체 → ④ 표본의 한글 구절 자리표시 →
⑤ 흔적 검사 → ⑥ 사본 안에서 검증(verify.sh).
값은 어디에도 출력하지 않고 종류 · 파일 이름 · 개수만 낸다. 표준 라이브러리만 쓴다.

사용: `python scripts/export_public.py --out <저장소 밖 빈 폴더>`
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import posixpath
import re
import shutil
import sqlite3
import subprocess
import sys
import unicodedata
import urllib.parse
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping, Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import check_leaks  # noqa: E402
import make_fixtures  # noqa: E402

from collector.config import Paths  # noqa: E402

# 공개 사본에 넣을 파일 — 포함 규칙(허용 목록). 여기 없는 추적 파일은 들어가지 않는다.
INCLUDED_PREFIXES = (
    "collector/",
    "browser/",
    "sites/",
    "server/",
    "config/",
    "scripts/",
    "tests/",
)
INCLUDED_FILES = frozenset(
    {
        "README.md",
        "README_KO.md",
        "LICENSE",
        "docs/SPEC.md",
        "docs/PLAN.md",
        "docs/DESIGN.md",
        ".gitignore",
        ".env.example",
        "pyproject.toml",
        "requirements.txt",
        "requirements-dev.txt",
    }
)
IMAGE_PREFIX = "docs/images/"
IMAGE_REF_RE = re.compile(r"[\w./-]*images/[\w./-]+\.(?:png|jpe?g|gif|svg|webp)", re.IGNORECASE)
# 자리표시 종류. 같은 글자가 여러 종류에 있으면 앞 종류가 이긴다.
KINDS = ("영상 제목", "게시물", "책", "페이지 제목", "글 제목", "매체", "가림", "계정 식별자")
# 글자 수는 숫자 · 공백을 뺀 글자 수로 센다.
MIN_VALUE_LEN = 4
# 숫자만 있는 값(위키독스 책 번호 등)을 대응표에 넣는 종류와 최소 자릿수.
# 이 종류는 숫자를 와일드카드로 바꾸지 않고 같은 숫자만 찾는다(앞뒤가 숫자가 아닐 때만).
# 숫자 값을 빼면 공개 사본에 번호가 남았다(12-11).
EXACT_DIGIT_KINDS = frozenset({"계정 식별자"})
MIN_DIGIT_VALUE_LEN = 5
MIN_REAL_ID_LEN = 6
# 긴 한글 글(캡션 · 블로그 본문)을 표본에서 가리는 대상.
LONG_TITLE_DIRS = ("tests/fixtures/",)
LONG_TITLE_SKIP: frozenset[str] = frozenset()
# CSV 는 열 이름 줄(한글 20자 이상)을 가리면 헤더 검사가 깨져 뺀다(adpost 표본, 12-10 확인).
LONG_TITLE_SKIP_SUFFIXES = frozenset({".csv"})
# 검증 뒤 지울 캐시 폴더 이름.
CACHE_DIR_NAMES = frozenset({".pytest_cache", ".mypy_cache", ".ruff_cache", "__pycache__"})
TEXT_SUFFIXES_SKIP = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp", ".sqlite3", ".db"})
DIGITS = "0123456789"

# 주소 속 식별자 모양: (종류, 찾는 정규식(1번 그룹이 식별자), 가짜로 바꾸지 않는 접두어).
ACCOUNT_RE = re.compile(r"instagram\.com/([A-Za-z0-9._]{3,})/")
# 인스타 계정 자리에 와도 계정이 아닌 경로 이름(`instagram.com/reel/…` 등).
NOT_ACCOUNT_NAMES = frozenset({"reel", "reels", "explore", "stories", "accounts", "tv", "direct"})
SHAPE_RULES: tuple[tuple[str, re.Pattern[str], tuple[str, ...]], ...] = (
    ("인스타 계정", ACCOUNT_RE, ("example_account", "REDACTED", "FAKE")),
    ("인스타 게시물 코드", re.compile(r"/(?:p|reel)/([A-Za-z0-9_-]{5,})"), ("FAKE",)),
    (
        "유튜브 채널",
        re.compile(r"youtube\.com/channel/(UC[A-Za-z0-9_-]{6,})"),
        ("UCexample", "UCfake", "FAKE"),
    ),
    (
        "유튜브 영상",
        re.compile(r"(?:youtu\.be/|watch\?v=|/shorts/)([A-Za-z0-9_-]{6,})"),
        ("FAKE",),
    ),
    # 위키독스 쪽 번호(쪽 · 책). 예시 책 번호 10001–10003 은 `_is_real_token` 에서 뺀다.
    ("위키독스 주소", re.compile(r"wikidocs\.net/(?:book/)?(\d+)(?!\d)"), ()),
    # 16자 이상 16진 객체 ID(링크 · `loc=` 안). 숫자만 있는 긴 수는 뺀다(a–f 글자 필요).
    (
        "16진 ID",
        re.compile(r"(?<![0-9A-Za-z])(?=[0-9a-fA-F]*[a-fA-F])([0-9a-fA-F]{16,})(?![0-9A-Za-z])"),
        (),
    ),
)
# 위키독스 예시 책 번호(공개 표본에 그대로 두는 값).
WIKIDOCS_EXAMPLE_IDS = frozenset({"10001", "10002", "10003"})
# 숫자만 바꾸는 종류(위키독스 쪽 번호). 가짜 값은 9 + 번호로 같은 자릿수를 맞춘다.
NUMERIC_SHAPE_KINDS = frozenset({"위키독스 주소"})
# 종류별 가짜 값의 접두어(뒤는 번호를 0으로 채워 원래 길이를 맞춘다).
SHAPE_FAKE_PREFIX = {
    "인스타 계정": "example_account",
    "인스타 게시물 코드": "FAKEPOST",
    "유튜브 채널": "UCfake",
    "유튜브 영상": "FAKEVID",
}

# 표본의 한글 구절 가리기: 한글 덩어리(공백으로 이어진 낱말), 이미 있는 자리표시, 퍼센트 인코딩.
HANGUL_RUN_RE = re.compile(r"[가-힣]+(?:[ \t]+[가-힣]+)*")
PERCENT_RUN_RE = re.compile(r"(?:%[0-9A-Fa-f]{2})+")
PLACEHOLDER_RE = re.compile(
    r"\[(?:글|" + "|".join(re.escape(kind) for kind in KINDS) + r") \d+(?:-\d+)?\]"
)
# 한글이어도 날짜 · 단위로 보고 그대로 두는 낱말.
UNIT_WORDS = frozenset(
    {
        "년",
        "월",
        "일",
        "시",
        "분",
        "초",
        "주",
        "주차",
        "원",
        "명",
        "개",
        "건",
        "회",
        "번",
        "쪽",
        "권",
        "개월",
        "시간",
        "오전",
        "오후",
        "오늘",
        "어제",
        "이번",
        "지난",
        "요일",
    }
)
FIXTURE_TEXT_SUFFIXES = frozenset({".txt", ".json", ".csv"})
LABEL_SUFFIXES = frozenset({".py", ".mjs", ".js", ".html", ".json"})
LABEL_DIRS = ("sites/", "collector/", "browser/", "server/")

# 금융 칸(예금주 · 은행 · 계좌): 고정 가짜 값만 허용.
FINANCE_COLUMNS = frozenset({"예금주", "은행", "계좌", "계좌번호"})
FINANCE_LINE_RE = re.compile(r'(?:예금주|은행|계좌)\w*"?\s*[:=|]\s*"?(\{[^}\n]*\}|[^"\n,}|]*)')
FINANCE_FAKE_RE = re.compile(
    r"\[[^\]\n]*\]|\{[^}\n]*\}|REDACTED|FAKE\w*|example\w*|[-*x0]*", re.IGNORECASE
)


class ExportError(Exception):
    """사본을 만들 수 없는 경우(출력 폴더가 저장소 안이거나 비어 있지 않음 등)."""


def nfc(text: str) -> str:
    """유니코드를 NFC 로 맞춘다.

    Args:
        text: 맞출 글자.

    Returns:
        NFC 글자.
    """
    return unicodedata.normalize("NFC", text)


def git_head_files(repo: Path) -> list[str]:
    """커밋된 파일(HEAD) 목록. 작업 폴더의 변경은 보지 않는다.

    Args:
        repo: 저장소 루트.

    Returns:
        저장소 기준 상대 경로(슬래시) 목록.
    """
    listed = subprocess.run(
        ["git", "ls-tree", "-r", "-z", "--name-only", "HEAD"],
        cwd=repo,
        capture_output=True,
        check=True,
    )
    return [name for name in listed.stdout.decode("utf-8").split("\0") if name]


def head_bytes(repo: Path, rel: str) -> bytes:
    """커밋된 파일 내용(`git show HEAD:<경로>`).

    Args:
        repo: 저장소 루트.
        rel: 저장소 기준 상대 경로.

    Returns:
        커밋된 파일의 바이트.
    """
    shown = subprocess.run(
        ["git", "show", f"HEAD:{rel}"], cwd=repo, capture_output=True, check=True
    )
    return shown.stdout


def warn_uncommitted(repo: Path) -> int:
    """커밋 안 된 변경이 있으면 한 줄로 경고한다. 사본은 항상 HEAD 기준이다.

    Args:
        repo: 저장소 루트.

    Returns:
        커밋 안 된 항목 개수.
    """
    status = subprocess.run(
        ["git", "status", "--porcelain"], cwd=repo, capture_output=True, text=True, check=True
    )
    count = sum(1 for line in status.stdout.splitlines() if line.strip())
    if count:
        print(f"경고: 커밋 안 된 변경 {count}건 — 사본은 커밋된 내용(HEAD) 기준으로 만든다")
    return count


def is_included(rel: str) -> bool:
    """포함 규칙에 맞는 경로인지 본다(그림은 따로 참조로 고른다).

    Args:
        rel: 저장소 기준 상대 경로.

    Returns:
        포함 규칙에 맞으면 True.
    """
    return rel in INCLUDED_FILES or rel.startswith(INCLUDED_PREFIXES)


def select_files(repo: Path) -> list[str]:
    """공개 사본에 넣을 파일 목록을 만든다.

    포함: `INCLUDED_PREFIXES` · `INCLUDED_FILES` 에 맞는 커밋된 파일, 그리고 포함되는 문서가
    참조하는 `docs/images/` 그림. 나머지 추적 파일(CLAUDE.md · TASKS 등)은 들어가지 않는다.

    Args:
        repo: 저장소 루트.

    Returns:
        복사할 상대 경로 목록(정렬됨).
    """
    tracked = git_head_files(repo)
    included = [rel for rel in tracked if is_included(rel)]
    images = {rel for rel in tracked if rel.startswith(IMAGE_PREFIX)}
    referenced: set[str] = set()
    for md in included:
        if not md.endswith(".md"):
            continue
        text = head_bytes(repo, md).decode("utf-8", errors="replace")
        base = posixpath.dirname(md)
        for ref in IMAGE_REF_RE.findall(text):
            candidates = {posixpath.normpath(posixpath.join(base, ref)), posixpath.normpath(ref)}
            for candidate in candidates:
                if candidate in images:
                    referenced.add(candidate)
    return sorted(set(included) | referenced)


def value_forms(value: str) -> list[str]:
    """글자 하나가 파일 안에 나타날 수 있는 모양들: NFC · NFD(맥) 글자 × 원래 · JSON 이스케이프.

    맥에서 쓴 파일은 한글이 자모로 쪼개진 NFD 이므로 두 표기를 모두 찾는다.

    Args:
        value: 원본 글자.

    Returns:
        찾을 모양 목록(중복 없음).
    """
    forms: list[str] = []
    for base in (
        unicodedata.normalize("NFC", value),
        unicodedata.normalize("NFD", value),
    ):
        for form in (
            base,
            json.dumps(base, ensure_ascii=False)[1:-1],
            json.dumps(base)[1:-1],
        ):
            if form not in forms:
                forms.append(form)
    return forms


def kind_of(placeholder: str) -> str:
    """`[영상 제목 1]` 같은 자리표시에서 종류 이름(`영상 제목`)을 꺼낸다."""
    return placeholder[1 : placeholder.rindex(" ")]


def _letter_count(value: str) -> int:
    """숫자 · 공백을 뺀 글자 수. 4글자 미만 · 숫자만 있는 값을 거르는 데 쓴다."""
    return len(re.sub(r"[\d\s]", "", value))


def _signature(value: str) -> str:
    """같은 자리표시로 묶을 값의 서명: 숫자는 9로, 대소문자는 무시."""
    return re.sub(r"\d", "9", nfc(value)).casefold()


def build_table(values: Mapping[str, Sequence[str]]) -> tuple[dict[str, str], Counter[str]]:
    """원본 글자 → 자리표시 대응표를 만든다.

    종류마다 글자를 정렬해 1부터 번호를 붙인다. 글자 수 미달 · 같은 서명(숫자만 다른 값)은 뺀다.
    대응표의 키는 원래 모양이고, 찾을 때는 숫자 자리를 `\\d` 로 바꾼 정규식(대소문자 무시)을 쓴다.

    Args:
        values: 종류 이름 → 원본 글자 목록.

    Returns:
        (찾을 모양 → 자리표시 사전, 종류별 글자 개수).
    """
    table: dict[str, str] = {}
    counts: Counter[str] = Counter()
    seen: set[str] = set()
    for kind in KINDS:
        for value in sorted({nfc(v) for v in values.get(kind, ())}):
            if kind in EXACT_DIGIT_KINDS and value.isdigit():
                # 숫자만 있는 값은 서명을 숫자 그대로 둬서 다른 번호끼리 합쳐지지 않게 한다.
                if len(value) < MIN_DIGIT_VALUE_LEN or value in seen:
                    continue
                signature = value
            else:
                signature = _signature(value)
                if _letter_count(value) < MIN_VALUE_LEN or signature in seen:
                    continue
            seen.add(signature)
            counts[kind] += 1
            placeholder = f"[{kind} {counts[kind]}]"
            for form in value_forms(value):
                table.setdefault(form, placeholder)
    return table, counts


def _digit_source(form: str) -> str:
    """글자 모양 하나를 정규식으로: 숫자 한 글자 → `\\d`, 나머지는 이스케이프."""
    return "".join("\\d" if char in DIGITS else re.escape(char) for char in form)


def _exact_source(form: str) -> str:
    """숫자만 있는 모양을 정규식으로: 그대로 찾되 앞뒤가 숫자이면 안 된다(다른 번호의 일부 아님)."""
    return r"(?<!\d)" + re.escape(form) + r"(?!\d)"


def _anchor(form: str) -> str:
    """모양에서 숫자가 없는 가장 긴 조각(소문자). 본문에 없으면 그 모양은 건너뛴다."""
    return max(re.split(r"\d", form.lower()), key=len)


def _replace_forms(
    text: str, table: Mapping[str, str], state: dict[tuple[str, str], str] | None = None
) -> tuple[str, list[str]]:
    """긴 모양부터 한 번씩 찾아 자리표시로 바꾼다(숫자 · 대소문자 무시).

    원본 글자와 똑같이 맞으면 대응표의 자리표시(`[책 1]`)를 쓰고, 숫자만 다른 변형은
    `[책 1-1]` · `[책 1-2]` 처럼 따로 번호를 매겨 서로 구별되게 한다(같은 변형은 같은 번호).
    바뀐 자리는 임시 표식으로 가려 두어, 짧은 모양이 앞에서 바뀐 자리를 다시 건드리지 않는다.
    본문에 없는 모양은 조각 검사로 건너뛰어 큰 글에서도 빠르다.

    Args:
        text: 바꿀 글자.
        table: `build_table` 의 대응표.
        state: 여러 글자에 걸쳐 변형 번호를 공유하는 사전. 없으면 새로 만든다.

    Returns:
        (바뀐 글자, 찾은 자리표시 목록 — 찾은 순서대로 한 개씩).
    """
    variants: dict[tuple[str, str], str] = {} if state is None else state
    lowered = text.lower()
    can_filter = len(lowered) == len(text)
    found: list[str] = []
    out = text
    for form in sorted(table, key=len, reverse=True):
        anchor = _anchor(form)
        if can_filter and anchor and anchor not in lowered:
            continue
        source = _exact_source(form) if form.isdigit() else _digit_source(form)
        pattern = re.compile(source, re.IGNORECASE)
        base = table[form]

        def _mark(match: re.Match[str], base: str = base) -> str:
            matched = match.group(0)
            if base.startswith("[계정 식별자") and check_leaks.is_github_repo_path(
                match.string, match.start(), match.end()
            ):
                return matched  # 깃허브 저장소 경로 안은 그대로 둔다(흔적 아님)
            if matched in table:
                placeholder = table[matched]
            else:
                key = (base, matched.casefold())
                if key not in variants:
                    count = sum(1 for known in variants if known[0] == base) + 1
                    variants[key] = f"{base[:-1]}-{count}]"
                placeholder = variants[key]
            found.append(placeholder)
            return f"\x00{len(found) - 1}\x00"

        out = pattern.sub(_mark, out)
    out = re.sub("\x00(\\d+)\x00", lambda m: found[int(m.group(1))], out)
    return out, found


def _placeholder_hits(text: str, table: Mapping[str, str]) -> list[str]:
    """글자 안에서 찾은 원본 모양마다 자리표시를 돌려준다(값은 돌려주지 않는다)."""
    return _replace_forms(text, table)[1]


def redact_text(
    text: str, table: Mapping[str, str], state: dict[tuple[str, str], str] | None = None
) -> str:
    """글자 안의 원본 글자를 자리표시로 바꾼다(숫자 · 대소문자 무시, 긴 것부터).

    Args:
        text: 바꿀 글자.
        table: `build_table` 의 대응표.
        state: 변형 번호를 여러 글자에 걸쳐 공유하는 사전(사본 전체 처리에 쓴다).

    Returns:
        바뀐 글자.
    """
    return _replace_forms(text, table, state)[0]


def _fake_token(prefix: str, number: int, length: int) -> str:
    """접두어 + 번호(0으로 채워 원래 길이에 맞춤)."""
    body = str(number)
    width = length - len(prefix)
    if width > len(body):
        body = body.zfill(width)
    return prefix + body


def _fake_digits(number: int, length: int) -> str:
    """같은 자릿수의 가짜 숫자(맨 앞 9 + 번호)를 만든다.

    Args:
        number: 1부터 매기는 번호.
        length: 원래 숫자 글자 수.

    Returns:
        `length` 자리 숫자 글자.

    Raises:
        ValueError: 번호가 자릿수 안에 들어가지 않을 때.
    """
    width = length - 1
    if number >= 10**width:
        raise ValueError("가짜 숫자 자릿수 부족")
    return "9" + str(number).zfill(width)


def _fake_hex(number: int, length: int) -> str:
    """같은 길이의 가짜 16진 글자(맨 앞 fa + 번호)를 만든다.

    Args:
        number: 1부터 매기는 번호.
        length: 원래 글자 수.

    Returns:
        `length` 자리 16진 글자 소문자.

    Raises:
        ValueError: 번호가 자릿수 안에 들어가지 않을 때.
    """
    width = length - 2
    if number >= 16**width:
        raise ValueError("가짜 16진 자릿수 부족")
    return "fa" + format(number, f"0{width}x")


def _is_real_token(kind: str, token: str, excluded: tuple[str, ...]) -> bool:
    """가짜로 바꿀 식별자인지: 이미 가짜 접두어가 붙었거나 경로 이름이면 아니다."""
    if token.startswith(excluded):
        return False
    if kind == "위키독스 주소" and token in WIKIDOCS_EXAMPLE_IDS:
        return False
    return not (kind == "인스타 계정" and token in NOT_ACCOUNT_NAMES)


def _shape_matches(
    text: str, fake_values: frozenset[str] = frozenset()
) -> Iterator[tuple[str, re.Match[str]]]:
    """글자 안의 식별자 모양(가짜 값 제외) → (종류, 일치).

    Args:
        text: 검사할 글자.
        fake_values: 이미 정한 가짜 값 집합(숫자 · 16진처럼 접두어로 가려지지 않는 값).

    Yields:
        (종류, 일치) 쌍.
    """
    for kind, pattern, excluded in SHAPE_RULES:
        for match in pattern.finditer(text):
            token = match.group(1)
            if token in fake_values:
                continue
            if _is_real_token(kind, token, excluded):
                yield kind, match


def shape_fakes(texts: Iterable[str]) -> dict[str, dict[str, str]]:
    """사본 전체에서 찾은 식별자 모양에 같은 가짜 값을 정한다(같은 값 → 같은 가짜 값).

    Args:
        texts: 사본의 글자 파일 내용들.

    Returns:
        종류 → (실제 식별자 → 가짜 값) 사전.
    """
    seen: dict[str, set[str]] = {kind: set() for kind, _, _ in SHAPE_RULES}
    for text in texts:
        for kind, match in _shape_matches(text):
            seen[kind].add(match.group(1))
    fakes: dict[str, dict[str, str]] = {}
    for kind, _, _ in SHAPE_RULES:
        mapping: dict[str, str] = {}
        for number, token in enumerate(sorted(seen[kind]), start=1):
            if kind in NUMERIC_SHAPE_KINDS:
                mapping[token] = _fake_digits(number, len(token))
            elif kind == "16진 ID":
                mapping[token] = _fake_hex(number, len(token))
            elif kind == "인스타 계정":
                prefix = SHAPE_FAKE_PREFIX[kind]
                mapping[token] = prefix if number == 1 else f"{prefix}_{number}"
            else:
                mapping[token] = _fake_token(SHAPE_FAKE_PREFIX[kind], number, len(token))
        fakes[kind] = mapping
    return fakes


def apply_shapes(text: str, fakes: Mapping[str, Mapping[str, str]]) -> str:
    """식별자 모양의 식별자 부분만 가짜 값으로 바꾼다(주소 나머지는 그대로).

    Args:
        text: 바꿀 글자.
        fakes: `shape_fakes` 의 결과.

    Returns:
        바뀐 글자.
    """
    for kind, pattern, _ in SHAPE_RULES:
        mapping = fakes.get(kind, {})

        def _sub(match: re.Match[str], mapping: Mapping[str, str] = mapping) -> str:
            token = match.group(1)
            if token not in mapping:
                return match.group(0)
            whole = match.group(0)
            start = match.start(1) - match.start(0)
            end = match.end(1) - match.start(0)
            return whole[:start] + mapping[token] + whole[end:]

        text = pattern.sub(_sub, text)
    return text


def collect_values(paths: Paths) -> dict[str, list[str]]:
    """본인 콘텐츠 글자를 종류별로 모은다. DB 는 읽기 전용으로만 연다.

    - 로컬 DB `value_text`: 키가 `video_title` → 영상 제목, `media_ref` → 게시물
    - 로컬 DB dims: `book`(위키독스 제외) → 책, `page` → 페이지 제목,
      `title` → 글 제목, `media` → 매체
    - 가림 목록(`redact_terms.txt`) → 가림, 사이트 변수 파일 값 → 계정 식별자

    Args:
        paths: 데이터 뿌리 묶음.

    Returns:
        종류 이름 → 글자 목록. 파일이나 DB 가 없으면 그 부분은 빈 목록.
    """
    values: dict[str, set[str]] = {kind: set() for kind in KINDS}
    if paths.db.is_file():
        conn = sqlite3.connect(f"file:{paths.db}?mode=ro", uri=True)
        try:
            for key, text in conn.execute(
                "SELECT key, value_text FROM metrics WHERE value_text IS NOT NULL"
            ):
                if not isinstance(text, str):
                    continue
                if key.endswith("video_title"):
                    values["영상 제목"].add(text)
                elif key.endswith("media_ref"):
                    values["게시물"].add(text)
            dim_kinds = {"book": "책", "page": "페이지 제목", "title": "글 제목", "media": "매체"}
            dims_rows = conn.execute("SELECT site, dims FROM metrics WHERE dims != '{}'")
            for site, dims_text in dims_rows:
                dims = json.loads(dims_text)
                for dim, text in dims.items():
                    if not isinstance(text, str) or dim not in dim_kinds:
                        continue
                    if dim == "book" and site == "wikidocs":
                        continue  # 위키독스 책은 이미 예시 번호
                    values[dim_kinds[dim]].add(text)
        finally:
            conn.close()
    values["가림"].update(check_leaks.load_redact_terms(paths.home / "redact_terms.txt"))
    values["계정 식별자"].update(
        value for _, value in check_leaks.load_site_var_values(paths.site_vars)
    )
    return {kind: sorted(items) for kind, items in values.items()}


def collect_real_ids(paths: Paths) -> set[str]:
    """흔적 검사용 실제 식별자: 원본의 유튜브 · 인스타 식별자 + 프로필 격자 코드 + DB 값.

    Args:
        paths: 데이터 뿌리 묶음.

    Returns:
        길이 `MIN_REAL_ID_LEN` 이상인 식별자 집합. 값은 호출하는 쪽에서 출력하지 않는다.
    """
    ids = set(check_leaks.load_real_ids(paths.raw))
    # 프로필 격자 원본(profile*.txt 와 profile*.snap.txt 를 모두 잡는다).
    for profile in sorted(paths.raw.glob("*/instagram/profile*.txt")):
        text = profile.read_text(encoding="utf-8", errors="replace")
        ids.update(match.group(1) for match in check_leaks.INSTAGRAM_CODE_RE.finditer(text))
    if paths.db.is_file():
        conn = sqlite3.connect(f"file:{paths.db}?mode=ro", uri=True)
        try:
            for (dims_text,) in conn.execute("SELECT dims FROM metrics WHERE dims != '{}'"):
                for dim, text in json.loads(dims_text).items():
                    if dim in ("video", "post") and isinstance(text, str):
                        ids.add(text)
        finally:
            conn.close()
    return {value for value in ids if len(value) >= MIN_REAL_ID_LEN}


def _text_files(root: Path) -> Iterator[Path]:
    """사본 안의 파일 중 글자로 읽을 만한 것(.git · 캐시 · 그림 · DB 제외)."""
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        parts = path.relative_to(root).parts
        if ".git" in parts or any(part in CACHE_DIR_NAMES for part in parts):
            continue
        if path.suffix.lower() in TEXT_SUFFIXES_SKIP:
            continue
        yield path


def _read_text(path: Path) -> str | None:
    """UTF-8 글자로 읽는다. 바이너리이면 None."""
    try:
        return path.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        return None


def _csv_finance_hits(text: str) -> int:
    """CSV 의 금융 열(머리글 기준) 값 중 고정 가짜 값이 아닌 개수."""
    lines = nfc(text).splitlines()
    if not lines:
        return 0
    header = [cell.strip().strip('"') for cell in lines[0].split(",")]
    columns = [index for index, name in enumerate(header) if name in FINANCE_COLUMNS]
    count = 0
    for line in lines[1:]:
        cells = line.split(",")
        for column in columns:
            if column < len(cells):
                value = cells[column].strip().strip('"').strip()
                if not FINANCE_FAKE_RE.fullmatch(value):
                    count += 1
    return count


def finance_hits(path: Path, text: str) -> int:
    """금융 칸(예금주 · 은행 · 계좌)에 고정 가짜 값이 아닌 값이 든 칸 수. 값은 돌려주지 않는다.

    Args:
        path: 검사할 파일 경로(CSV 는 머리글 기준으로 본다).
        text: 파일 내용.

    Returns:
        고정 가짜 값(`[글 N]` · `{이름}` · REDACTED · FAKE… · example… · 빈 값)이 아닌 칸 수.
    """
    if path.suffix.lower() == ".csv":
        return _csv_finance_hits(text)
    return sum(
        1
        for match in FINANCE_LINE_RE.finditer(nfc(text))
        if not FINANCE_FAKE_RE.fullmatch(match.group(1).strip())
    )


def _is_finance_target(rel: str) -> bool:
    """금융 칸 검사 대상인지: 표본 데이터 파일(tests/fixtures/ 아래 .txt · .json · .csv)만.

    코드 · 문서의 규칙 정의 줄은 실제 금융 값이 될 수 없으므로 뺀다.

    Args:
        rel: 사본 안 상대 경로(POSIX 형식).

    Returns:
        검사 대상이면 참.
    """
    return rel.startswith("tests/fixtures/") and rel.endswith((".txt", ".json", ".csv"))


def find_traces(
    root: Path,
    table: Mapping[str, str],
    real_ids: set[str],
    fake_values: frozenset[str] = frozenset(),
) -> list[tuple[str, str, int]]:
    """사본에 남은 원본 흔적을 (종류, 파일, 개수)로 돌려준다. 값은 돌려주지 않는다.

    숫자 · 대소문자 무시 대응표 일치, 주소 속 식별자 모양(가짜 접두어 제외), 이메일,
    실제 식별자, 금융 칸 실제 값을 본다.

    Args:
        root: 사본 폴더.
        table: `build_table` 의 대응표(원본 글자 모양 포함).
        real_ids: 실제 식별자 집합.
        fake_values: 사본에서 가짜로 바꾼 식별자 값 집합(이 값들은 흔적이 아니다).

    Returns:
        흔적이 있는 (종류, 상대 경로, 개수) 목록. 없으면 빈 목록.
    """
    traces: list[tuple[str, str, int]] = []
    for path in _text_files(root):
        text = _read_text(path)
        if text is None:
            continue
        rel = path.relative_to(root).as_posix()
        hits: Counter[str] = Counter()
        for placeholder in _placeholder_hits(text, table):
            hits[kind_of(placeholder)] += 1
        for kind, _ in _shape_matches(text, fake_values):
            hits[kind] += 1
        finance = finance_hits(path, text) if _is_finance_target(rel) else 0
        if finance:
            hits["금융 칸"] += finance
        emails = check_leaks.find_emails(text)
        if emails:
            hits["이메일"] += len(emails)
        id_hits = sum(1 for real_id in real_ids if real_id in text)
        if id_hits:
            hits["실제 식별자"] += id_hits
        traces.extend((kind, rel, count) for kind, count in hits.items())
    return traces


def _long_title_targets(root: Path) -> list[Path]:
    """긴 글 가림을 적용할 사본 안 파일 목록."""
    targets: list[Path] = []
    for path in _text_files(root):
        rel = path.relative_to(root).as_posix()
        if rel in LONG_TITLE_SKIP or path.suffix.lower() in LONG_TITLE_SKIP_SUFFIXES:
            continue
        if any(rel.startswith(prefix) for prefix in LONG_TITLE_DIRS):
            targets.append(path)
    return targets


def _check_out_folder(repo: Path, out: Path) -> None:
    """출력 폴더가 저장소 밖이고 없거나 비어 있는지 본다.

    Raises:
        ExportError: 저장소 안이거나 비어 있지 않을 때.
    """
    resolved = out.expanduser().resolve()
    if resolved == repo or repo in resolved.parents:
        raise ExportError("출력 폴더가 저장소 안에 있음 — 저장소 밖 폴더를 지정")
    if resolved.exists() and (not resolved.is_dir() or any(resolved.iterdir())):
        raise ExportError("출력 폴더가 비어 있지 않음 — 빈 폴더를 지정")


def _copy_files(repo: Path, out: Path, files: Sequence[str]) -> None:
    """선택된 파일을 커밋된 내용(HEAD) 그대로 사본 폴더에 쓴다."""
    for rel in files:
        target = out / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(head_bytes(repo, rel))


def _redact_tree(out: Path, table: Mapping[str, str]) -> None:
    """사본의 긴 글을 가리고, 모든 글자 파일에 숫자 무시 대응표를 적용한다."""
    state: dict[tuple[str, str], str] = {}
    for path in _long_title_targets(out):
        text = _read_text(path)
        if text is None:
            continue
        path.write_text(make_fixtures.redact_long_titles(text), encoding="utf-8")
    for path in _text_files(out):
        text = _read_text(path)
        if text is None:
            continue
        new_text = redact_text(text, table, state)
        if new_text != text:
            path.write_text(new_text, encoding="utf-8")


def _redact_shapes(out: Path) -> tuple[int, frozenset[str]]:
    """사본 전체의 식별자 모양을 가짜 값으로 바꾼다(같은 값 → 같은 가짜 값).

    Returns:
        (가짜 값으로 정한 식별자 개수, 가짜 값 집합). 집합은 흔적 검사에서 뺀다.
    """
    texts: dict[Path, str] = {}
    for path in _text_files(out):
        text = _read_text(path)
        if text is not None:
            texts[path] = text
    fakes = shape_fakes(texts.values())
    for path, text in texts.items():
        new_text = apply_shapes(text, fakes)
        if new_text != text:
            path.write_text(new_text, encoding="utf-8")
    fake_values = frozenset(value for mapping in fakes.values() for value in mapping.values())
    return len(fake_values), fake_values


def _js_string_literals(text: str) -> list[str]:
    """자바스크립트 문자열 값 목록. 주석은 빼고, 따옴표 · 백틱 안만 모은다."""
    literals: list[str] = []
    index = 0
    length = len(text)
    while index < length:
        if text.startswith("//", index):
            end = text.find("\n", index)
            index = length if end < 0 else end
            continue
        if text.startswith("/*", index):
            end = text.find("*/", index + 2)
            index = length if end < 0 else end + 2
            continue
        char = text[index]
        if char in "'\"`":
            buf: list[str] = []
            pos = index + 1
            while pos < length and text[pos] != char:
                if text[pos] == "\\" and pos + 1 < length:
                    buf.append(text[pos + 1])
                    pos += 2
                    continue
                if text[pos] == "\n" and char != "`":
                    break
                buf.append(text[pos])
                pos += 1
            literals.append("".join(buf))
            index = pos + 1
            continue
        index += 1
    return literals


def _python_string_literals(text: str) -> list[str] | None:
    """파이썬 문자열 값 목록(독스트링 제외). 구문 오류면 None."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return None
    docstring_ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = node.body
            if (
                body
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)
            ):
                docstring_ids.add(id(body[0].value))
    return [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in docstring_ids
    ]


def label_literals(path: Path, text: str) -> list[str]:
    """UI 라벨로 볼 글자 덩어리: 파이썬은 문자열 값, 자바스크립트는 따옴표 안, 나머지는 본문.

    Args:
        path: 파일 경로(확장자로 고른다).
        text: 파일 내용.

    Returns:
        글자 덩어리 목록.
    """
    if path.suffix == ".py":
        literals = _python_string_literals(text)
        return literals if literals is not None else [text]
    if path.suffix in (".mjs", ".js"):
        return _js_string_literals(text)
    return [text]


def label_spans(literal: str) -> set[str]:
    """글자 덩어리 안의 한글 구절(낱말 연속)을 모두 돌려준다."""
    spans: set[str] = set()
    for run in HANGUL_RUN_RE.findall(nfc(literal)):
        words = run.split()
        for start in range(len(words)):
            for end in range(start + 1, len(words) + 1):
                spans.add(" ".join(words[start:end]))
    return spans


def build_labels(root: Path) -> set[str]:
    """코드가 기대하는 UI 라벨: 사본의 sites · collector · browser · server · tests 문자열.

    Args:
        root: 사본 폴더(대응표 적용 뒤).

    Returns:
        한글 구절 집합.
    """
    spans: set[str] = set()
    for path in _text_files(root):
        rel = path.relative_to(root).as_posix()
        if path.suffix not in LABEL_SUFFIXES:
            if not (rel.startswith("tests/js/") and path.suffix == ".mjs"):
                continue
        in_source = rel.startswith(LABEL_DIRS)
        in_tests = rel.startswith("tests/") and "/" not in rel[len("tests/") :]
        in_js_tests = rel.startswith("tests/js/") and path.suffix == ".mjs"
        if not (in_source or in_tests or in_js_tests):
            continue
        text = _read_text(path)
        if text is None:
            continue
        for literal in label_literals(path, text):
            spans |= label_spans(literal)
    return spans


class _Labeler:
    """표본의 한글 구절을 자리표시 `[글 N]` 으로 바꾸는 도구. 같은 글은 같은 번호."""

    def __init__(self, labels: set[str]) -> None:
        """라벨 구절 집합을 받는다."""
        self.labels = labels
        # 라벨 구절의 최대 낱말 수 — 긴 글 덩어리에서 모든 구간을 보지 않도록 상한으로 쓴다.
        self.max_words = max((len(label.split()) for label in labels), default=1)
        self.numbers: dict[str, int] = {}

    def placeholder(self, text: str) -> str:
        """글 하나의 자리표시를 돌려준다(처음 보는 글이면 다음 번호)."""
        key = nfc(text)
        if key not in self.numbers:
            self.numbers[key] = len(self.numbers) + 1
        return f"[글 {self.numbers[key]}]"

    def redact_run(self, run: str) -> str:
        """한글 덩어리 하나: 라벨 구절 · 단위 낱말은 두고, 나머지 연속 낱말은 한 자리표시로."""
        parts = re.split(r"([ \t]+)", run)
        words = parts[0::2]
        seps = parts[1::2]
        count = len(words)
        keep = [False] * count
        index = 0
        while index < count:
            matched = index
            for end in range(min(count, index + self.max_words), index, -1):
                if " ".join(words[index:end]) in self.labels:
                    matched = end
                    break
            if matched == index and words[index] in UNIT_WORDS:
                matched = index + 1
            if matched > index:
                for position in range(index, matched):
                    keep[position] = True
                index = matched
            else:
                index += 1
        out: list[str] = []
        start = 0
        while start < count:
            flag = keep[start]
            end = start + 1
            while end < count and keep[end] == flag:
                end += 1
            group = words[start]
            for position in range(start + 1, end):
                group += seps[position - 1] + words[position]
            if start > 0:
                out.append(seps[start - 1])
            out.append(group if flag else self.placeholder(group))
            start = end
        return "".join(out)

    def redact_text(self, text: str) -> str:
        """글자 한 덩어리의 한글을 가린다. 기존 자리표시 · 퍼센트 인코딩 한글도 다룬다."""

        def _sub(match: re.Match[str]) -> str:
            whole = match.group(0)
            if PLACEHOLDER_RE.fullmatch(whole):
                return whole
            if whole.startswith("%"):
                decoded = urllib.parse.unquote(whole, errors="replace")
                if HANGUL_RUN_RE.search(decoded) and decoded not in self.labels:
                    return self.placeholder(decoded)
                return whole
            return self.redact_run(whole)

        return re.sub(
            "|".join([PLACEHOLDER_RE.pattern, PERCENT_RUN_RE.pattern, HANGUL_RUN_RE.pattern]),
            _sub,
            nfc(text),
        )


def _fixture_targets(root: Path) -> list[Path]:
    """한글을 가릴 표본 파일(tests/fixtures 의 .txt · .snap.txt · .json · .csv)."""
    return [
        path
        for path in _text_files(root)
        if path.relative_to(root).as_posix().startswith("tests/fixtures/")
        and path.suffix.lower() in FIXTURE_TEXT_SUFFIXES
    ]


def _redact_fixture_korean(out: Path, labels: set[str]) -> int:
    """표본의 한글 구절을 자리표시로 바꾼다. CSV 는 열 이름 줄을 두고, 라벨 구절은 그대로 둔다.

    Returns:
        정해진 자리표시 개수(글 기준).
    """
    labeler = _Labeler(labels)
    for path in _fixture_targets(out):
        text = _read_text(path)
        if text is None:
            continue
        if path.suffix.lower() == ".csv":
            lines = nfc(text).split("\n")
            body = [lines[0], *(labeler.redact_text(line) for line in lines[1:])]
            new_text = "\n".join(body)
        else:
            new_text = labeler.redact_text(text)
        if new_text != text:
            path.write_text(new_text, encoding="utf-8")
    return len(labeler.numbers)


def _run_checks(out: Path, venv: Path) -> list[str]:
    """사본 안에서 verify.sh 를 저장소의 venv 로 돌리고 단계별 줄을 돌려준다.

    Returns:
        verify.sh 출력 줄 목록(단계 이름과 PASS/FAIL/SKIP 만 있다).
    """
    # 설치 스크립트 · 실행 파일은 저장소의 venv 를 본다 — 사본에는 기호 링크로만 잇고 끝나면 지운다.
    (out / "venv").symlink_to(venv)
    # check_leaks 는 git ls-files 로 파일 목록을 얻으므로 사본에 임시 저장소를 만든다(커밋은 안 함).
    subprocess.run(["git", "init", "-q"], cwd=out, check=True)
    subprocess.run(["git", "add", "-A"], cwd=out, check=True)
    env = {**os.environ, "VERIFY_VENV": str(venv)}
    result = subprocess.run(
        ["bash", "scripts/verify.sh"], cwd=out, env=env, capture_output=True, text=True, check=False
    )
    return [line for line in result.stdout.splitlines() if line.strip()] or [
        f"FAILED: verify.sh 종료 코드 {result.returncode}"
    ]


def _clean_copy(out: Path) -> None:
    """검증이 남긴 링크 · 캐시 · 임시 git 저장소를 지운다. 지울 경로는 사본 안으로 한정한다."""
    venv_link = out / "venv"
    if venv_link.is_symlink():
        venv_link.unlink()
    git_dir = out / ".git"
    if git_dir.is_dir():
        shutil.rmtree(git_dir)
    for cache in out.rglob("*"):
        if cache.is_dir() and cache.name in CACHE_DIR_NAMES and out in cache.parents:
            shutil.rmtree(cache)


def export_public(
    repo: Path,
    out: Path,
    paths: Paths,
    *,
    run_checks: bool = True,
    venv: Path | None = None,
) -> int:
    """공개 사본을 만들고 단계별 한 줄씩 출력한다.

    Args:
        repo: 저장소 루트.
        out: 출력 폴더(저장소 밖, 없거나 빈 폴더).
        paths: 데이터 뿌리 묶음(DB · 가림 목록 · 사이트 변수).
        run_checks: 사본 안에서 verify.sh 를 돌릴지.
        venv: 검증에 쓸 저장소 venv 폴더. 기본은 `repo/venv`.

    Returns:
        모두 통과하면 0, 흔적이 있거나 검증이 실패하면 1.

    Raises:
        ExportError: 출력 폴더 조건을 어겼을 때.
    """
    repo = repo.resolve()
    out = out.expanduser().resolve()
    _check_out_folder(repo, out)
    out.mkdir(parents=True, exist_ok=True)
    warn_uncommitted(repo)

    files = select_files(repo)
    _copy_files(repo, out, files)
    print(f"복사 {len(files)}개 파일 (커밋된 내용 기준)")

    table, counts = build_table(collect_values(paths))
    _redact_tree(out, table)
    summary = " · ".join(f"{kind} {counts[kind]}" for kind in KINDS)
    print(f"대응표 {summary}")

    shapes, fake_values = _redact_shapes(out)
    print(f"식별자 모양 가짜 값 {shapes}개")

    labels = build_labels(out)
    fixture_marks = _redact_fixture_korean(out, labels)
    print(f"라벨 구절 {len(labels)}개 · 표본 한글 자리표시 {fixture_marks}개")

    # 흔적 검사는 사본의 글자 파일 기준. 실제 식별자는 원본 폴더 · DB 값에서 얻는다.
    traces = find_traces(out, table, collect_real_ids(paths), fake_values)
    if traces:
        for kind, rel, count in traces:
            print(f"흔적 {kind}: {rel} {count}건")
        print(f"흔적 {sum(count for _, _, count in traces)}건 — 공개 사본 중단")
        _clean_copy(out)
        return 1
    print("흔적 0")

    if not run_checks:
        _clean_copy(out)
        return 0

    venv_dir = venv if venv is not None else repo / "venv"
    if not (venv_dir / "bin" / "python").exists():
        raise ExportError("저장소 venv 가 없음 — 검증을 돌릴 수 없다")
    lines = _run_checks(out, venv_dir)
    _clean_copy(out)
    failed = [line for line in lines if line.startswith(("FAIL", "FAILED"))]
    steps = " ".join(line for line in lines if not line.startswith("ALL PASS"))
    if failed or not any(line == "ALL PASS" for line in lines):
        print(f"검증 FAIL — {steps}")
        return 1
    print(f"검증 PASS — {steps}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """명령행 진입점.

    Args:
        argv: 인자 목록(없으면 sys.argv).

    Returns:
        종료 코드.
    """
    parser = argparse.ArgumentParser(description="공개 저장소용 깨끗한 사본을 만든다.")
    parser.add_argument("--out", required=True, type=Path, help="저장소 밖 빈 출력 폴더")
    args = parser.parse_args(argv)
    try:
        return export_public(ROOT, args.out, Paths.default())
    except ExportError as exc:
        print(f"중단: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
