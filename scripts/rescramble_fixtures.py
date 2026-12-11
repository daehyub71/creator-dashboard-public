"""저장소 표본(`tests/fixtures/`)을 새 난수로 다시 섞는 한 번 쓰는 도구.

예전 숫자 바꾸기는 「원래 숫자를 뺀 9개 중에서」 골랐기 때문에 표본만 봐도 후보가 좁혀졌다.
이 도구는 같은 숫자 토큰을 모든 표본 파일에서 같은 새 토큰으로 바꾸되(대응표는 메모리에만 둔다),
새 값은 원래 값과 무관한 무작위다. 식별자 모양(계정 · 게시물 · 토큰 조각)은 가짜 값으로 바꾼다.
같은 대응표를 `tests/*.py` · `tests/js/*.mjs` 의 숫자 · 식별자 리터럴에도 적용한다.
대응표와 시드는 저장하지 않으며, 결과 값은 출력하지 않고 개수만 낸다. 표준 라이브러리만 쓴다.
"""

import argparse
import random
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import make_fixtures as mf  # noqa: E402

FIXTURE_DIR = ROOT / "tests" / "fixtures"
TEST_DIR = ROOT / "tests"
FIXTURE_SUFFIXES = (".txt", ".json", ".csv")
# 테스트 파일에서는 숫자 앞뒤가 글자 · 점이 아닐 때만 숫자 리터럴로 본다(식별자 속 숫자 제외).
# 월/일 모양(11/10 · 12-09 · 11-10~12-09)은 날짜이므로 그대로 둔다. 추출기가 키로 쓴다.
MD_DATE_SRC = r"(?<![\d.:,/\-])\d{1,2}[/\-]\d{1,2}(?![\d.:,/\-])"
# 테스트 코드의 구조 값(인코딩 · HTTP 상태 · 버전 · 연도 · 16진수)은 표본 값이 아니므로 그대로 둔다.
TEST_KEEP_SRC = (
    r"utf-?\d+|HTTP \d+|python\d[\d.]*"
    r"|(?<![\w.])(?:100|200|201|204|301|302|400|401|403|404|408|409|429|500|502|503|1000|10000)(?![\w.])"
    rf"|{MD_DATE_SRC}"
    r"|(?<![\d.])\d+\.\d+\.\d+(?![\d.])|(?<!\d)(?:19|20)\d{2}(?!\d)|0x[0-9a-fA-F]+"
    r"|(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?![\d.])"  # IP 주소
)
# 표본 글자에서도 식별자 속 숫자(post_01 · book_10001 · ref=e5)와 JSON 오류 코드는 그대로 둔다.
# 파일 이름 · 쪽 id 와 짝을 이루는 값이라 바꾸면 묶음이 맞지 않는다.
FIXTURE_KEEP_SRC = (
    r'"(?:code|status)":\s*\d+|HTTP \d+|(?<=[A-Za-z_])\d+|(?<!\d)(?:19|20)\d{6}(?!\d)'
    rf'|{MD_DATE_SRC}'
    r'|수익내역\d+건'
    r'|(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?![\d.])'
)
FIXTURE_TOKEN_RE = re.compile(
    rf"(?P<keep>(?:{mf.PROTECTED_RE.pattern})|(?:{FIXTURE_KEEP_SRC}))"
    rf"|(?P<time>{mf.TIME_RE_SRC})|(?P<num>{mf.NUMBER_RE_SRC})"
)
TEST_TOKEN_RE = re.compile(
    rf"(?P<keep>(?:{mf.PROTECTED_RE.pattern})|(?:{TEST_KEEP_SRC}))"
    rf"|(?P<time>{mf.TIME_RE_SRC})"
    r"|(?<![\w.])(?P<num>\d+(?:,\d{3})*(?:\.\d+)?)(?![\w]|\.\d)"
)
# 테스트 숫자 리터럴: 세 자리 이상은 어디서나 대응표대로 바꾼다. 1–2 자리는 따옴표 안(표본 글자)일
# 때만 바꾼다 — 코드의 `date(2026, 12, 10)` · `range(2)` 같은 구조 값을 건드리지 않기 위해서다.
TEST_MIN_DIGITS = 3
# 이 줄 모양이면 숫자는 코드 구조 값이다(상태 코드 · 쪽 번호 · 제한 · 묶음 · 날짜 · 기간).
STRUCTURAL_LINE_RE = re.compile(
    r"status|code|HTTP|maxResults|startIndex|limit|timeout|wait|_ms|batch|len\(|range\("
    r"|date|timedelta|BackfillPlan|days|seen|sleep|\[:|\[-|DAY|offset|page=|per_page"
    r"|Hour|Minute|Calendar|plist|smtp|verifier|종료 코드|problems|message|지표|period|entry_count"
)
# 이 도구의 단위 테스트는 표본과 무관한 지어낸 값을 쓰므로 대응표 적용에서 뺀다.
TEST_EXCLUDED = ("test_rescramble_fixtures.py", "test_make_fixtures.py")


@dataclass
class Maps:
    """대응표 묶음. 메모리에만 두고 저장하지 않는다.

    Attributes:
        rng: 새 값을 뽑는 난수 생성기.
        ids: 원래 식별자 · 「pair:」 · 「handle:」 키 → 가짜 값.
        nums: 원래 숫자(쉼표 · 소수점 뺀 숫자열) → 새 숫자열.
        times: 원래 시각 글자 → 새 시각 글자.
    """

    rng: random.Random
    ids: dict[str, str] = field(default_factory=dict)
    nums: dict[str, str] = field(default_factory=dict)
    times: dict[str, str] = field(default_factory=dict)


def _num_key(token: str) -> str:
    """숫자 토큰의 대응표 키를 만든다. 쉼표는 뺀다. 소수 끝의 0 은 값이 같으므로 뺀다(948.0 → 948).

    Args:
        token: 숫자 토큰(예: `1,234` · `948.0` · `613.3`).

    Returns:
        숫자만 이은 키. 값이 0뿐이면 빈 문자열.
    """
    int_part, _, frac = token.partition(".")
    return int_part.replace(",", "") + frac.rstrip("0")


def _render_number(token: str, new_key: str) -> str:
    """원래 토큰의 쉼표 · 소수점 · 뒤의 0 자리에 새 키 숫자를 채운다.

    키 숫자 개수만큼만 새 숫자로 바꾸고, 그 뒤의 0(소수 끝 0)은 그대로 둔다.

    Args:
        token: 원래 숫자 토큰.
        new_key: `_num_key` 와 자릿수가 같은 새 숫자열.

    Returns:
        토큰 모양이 같은 새 글자.
    """
    digits = iter(new_key)
    out: list[str] = []
    for char in token:
        if char.isdigit():
            out.append(next(digits, char))
        else:
            out.append(char)
    return "".join(out)


def scramble_fixture_text(text: str, maps: Maps) -> str:
    """표본 글자의 숫자 · 시각을 대응표로 바꾼다. 보호 모양은 그대로 둔다.

    Args:
        text: 식별자 단계까지 끝난 표본 글자.
        maps: 대응표 묶음(같은 원래 값은 같은 새 값을 받는다).

    Returns:
        숫자가 새 값으로 바뀐 글자.
    """

    def _sub(match: re.Match[str]) -> str:
        token = match.group(0)
        if match.group("keep") is not None:
            return token
        if match.group("time") is not None:
            if token not in maps.times:
                maps.times[token] = mf._scramble_time(token, maps.rng)
            return maps.times[token]
        key = _num_key(token)
        if not key:
            return token
        if key not in maps.nums:
            maps.nums[key] = mf._scramble_number(key, maps.rng)
        return _render_number(token, maps.nums[key])

    return FIXTURE_TOKEN_RE.sub(_sub, text)


def redact_fixture_ids(text: str, maps: Maps) -> str:
    """표본 글자의 식별자를 가짜 값으로 바꾼다(대응표에 기록).

    Args:
        text: 원래 표본 글자.
        maps: 대응표 묶음.

    Returns:
        식별자가 가짜 값으로 바뀐 글자.
    """
    return mf.redact_identifiers(text, maps.ids, maps.rng)


def _replace_id_literals(text: str, ids: dict[str, str]) -> tuple[str, int]:
    """테스트 글자에 든 식별자 리터럴을 대응표대로 바꾼다.

    Args:
        text: 테스트 파일 글자.
        ids: 식별자 대응표(`pair:` · `handle:` 키 포함).

    Returns:
        (바뀐 글자, 바뀐 자리 수).
    """
    count = 0
    for key, value in ids.items():
        if key.startswith("pair:"):
            literal = key[len("pair:") :]
            pattern = re.compile(re.escape(literal))
        elif key.startswith("handle:"):
            name = key[len("handle:") :]
            pattern = re.compile(rf"@{re.escape(name)}(?![\w.\-])")
            value = f"@{value}"
        else:
            pattern = re.compile(rf"(?<![A-Za-z0-9_\-]){re.escape(key)}(?![A-Za-z0-9_\-])")
        # 가짜 값에는 역슬래시가 없지만, 치환 글자로 안전하게 넣는다.
        text, n = pattern.subn(value.replace("\\", "\\\\"), text)
        count += n
    return text, count


def _may_change(text: str, pos: int, key: str) -> bool:
    """테스트 숫자 리터럴을 바꿀지 정한다.

    따옴표 안의 값과 세 자리 이상은 표본 값으로 본다. 한두 자리 정수는 구조 값이 많아 그대로 둔다.

    Args:
        text: 전체 글자.
        pos: 숫자가 시작하는 위치.
        key: 숫자 대응표 키.

    Returns:
        바꾸면 참.
    """
    if _structural_line(text, pos):
        return False
    if _inside_quotes(text, pos) or len(key) >= TEST_MIN_DIGITS:
        return True
    # 검증 줄(assert · == · approx)의 두 자리 이상 정수 · 소수 값은 표본 값으로 본다.
    return len(key) >= 2 and _on_check_line(text, pos)


def _on_check_line(text: str, pos: int) -> bool:
    """`pos` 가 든 줄이 검증 줄(assert · == · approx · !=)인지 본다.

    Args:
        text: 전체 글자.
        pos: 위치.

    Returns:
        검증 줄이면 참.
    """
    line_start = text.rfind("\n", 0, pos) + 1
    line_end = text.find("\n", pos)
    line = text[line_start : line_end if line_end != -1 else len(text)]
    return bool(re.search(r"assert|==|approx|!=", line))


def _structural_line(text: str, pos: int) -> bool:
    """`pos` 가 든 줄이 구조 값(상태 · 쪽 번호 · 제한 · 묶음 · 날짜 · 기간) 줄이면 참.

    이런 줄의 숫자는 표본 값이 아니라 코드가 정한 값이므로 바꾸지 않는다.

    Args:
        text: 전체 글자.
        pos: 위치.

    Returns:
        구조 값 줄이면 참.
    """
    line_start = text.rfind("\n", 0, pos) + 1
    line_end = text.find("\n", pos)
    line = text[line_start : line_end if line_end != -1 else len(text)]
    return bool(STRUCTURAL_LINE_RE.search(line))


def _inside_quotes(text: str, pos: int) -> bool:
    """같은 줄에서 `pos` 앞까지 따옴표(" ' `)가 열린 채인지 본다.

    Args:
        text: 전체 글자.
        pos: 확인할 위치.

    Returns:
        따옴표 안이면 참.
    """
    line_start = text.rfind("\n", 0, pos) + 1
    segment = text[line_start:pos]
    return any(segment.count(quote) % 2 == 1 for quote in ('"', "'", "`"))


def scramble_test_text(text: str, maps: Maps) -> tuple[str, int]:
    """테스트 글자의 식별자 · 숫자 리터럴을 대응표대로 바꾼다. 표본에서 온 값만 바뀐다.

    Args:
        text: 테스트 파일 글자.
        maps: 대응표 묶음.

    Returns:
        (바뀐 글자, 바뀐 리터럴 수).
    """
    text, count = _replace_id_literals(text, maps.ids)

    def _sub(match: re.Match[str]) -> str:
        nonlocal count
        token = match.group(0)
        if match.group("keep") is not None:
            return token
        if match.group("time") is not None:
            new = maps.times.get(token, token)
        else:
            key = _num_key(token)
            if key not in maps.nums:
                return token
            if not _may_change(text, match.start(), key):
                return token
            new = _render_number(token, maps.nums[key])
        if new != token:
            count += 1
        return new

    return TEST_TOKEN_RE.sub(_sub, text), count


def _fixture_files() -> list[Path]:
    """표본 파일 목록(텍스트 · JSON · CSV)을 돌려준다.

    Returns:
        정렬된 파일 경로 목록.
    """
    return sorted(
        path
        for path in FIXTURE_DIR.rglob("*")
        if path.is_file() and path.suffix in FIXTURE_SUFFIXES
    )


def _test_files() -> list[Path]:
    """테스트 파일 목록(`tests/*.py` · `tests/js/*.mjs`)을 돌려준다.

    Returns:
        정렬된 파일 경로 목록.
    """
    found = list(TEST_DIR.glob("*.py")) + list((TEST_DIR / "js").glob("*.mjs"))
    return sorted(path for path in found if path.name not in TEST_EXCLUDED)


def main() -> None:
    """표본과 테스트 리터럴을 새 난수로 다시 섞고 개수만 출력한다."""
    parser = argparse.ArgumentParser(description="표본 숫자 · 식별자를 새 난수로 다시 섞는다.")
    parser.add_argument("--seed", type=int, default=None, help="난수 시드(저장 안 함)")
    parser.add_argument("--dry-run", action="store_true", help="파일을 쓰지 않고 개수만 낸다")
    args = parser.parse_args()

    maps = Maps(rng=random.Random(mf.new_seed() if args.seed is None else args.seed))

    fixtures = _fixture_files()
    changed_fixtures = 0
    for path in fixtures:
        old = path.read_text(encoding="utf-8")
        new = scramble_fixture_text(redact_fixture_ids(old, maps), maps)
        if new != old:
            changed_fixtures += 1
            if not args.dry_run:
                path.write_text(new, encoding="utf-8")

    changed_tests = 0
    literals = 0
    for path in _test_files():
        old = path.read_text(encoding="utf-8")
        new, count = scramble_test_text(old, maps)
        literals += count
        if new != old:
            changed_tests += 1
            if not args.dry_run:
                path.write_text(new, encoding="utf-8")

    print(
        f"표본 {changed_fixtures}/{len(fixtures)} 파일 다시 섞음 · "
        f"식별자 {len(maps.ids)}종 · 숫자 토큰 {len(maps.nums)}종 · 시각 {len(maps.times)}종"
    )
    print(f"테스트 {changed_tests} 파일 · 리터럴 {literals}곳 대응표 적용")


if __name__ == "__main__":
    main()
