"""실수집 원본을 가짜 수치 표본으로 바꾸는 스크립트.

원본 날짜 폴더의 `*.txt`(본문 글자 · 접근성 스냅샷)를 읽어, 숫자는 같은 모양의 다른 숫자로,
이메일 · 지정 용어 · 긴 한글 제목은 가린 뒤 `--out` 아래 같은 이름으로 쓴다.
날짜 · 시각은 추출기가 키로 쓰므로 바꾸지 않는다. 표준 라이브러리만 쓴다.
"""

import argparse
import random
import re
import secrets
import unicodedata
from pathlib import Path

MAX_BYTES = 2 * 1024 * 1024
MAX_LINES = 2000
TERMS_PATH = Path.home() / ".cache" / "creator-dashboard" / "redact_terms.txt"
SITES = ("youtube", "instagram", "wikidocs", "naver_blog", "adpost", "jakkawa", "bookk")
DIGITS = "0123456789"
FAKE_EMAIL = "user@example.com"
LONG_TITLE_MIN_HANGUL = 20

# 바꾸지 않을 날짜 · 연월 코드 모양. 위에서부터 차례로 맞춘다.
# 시각(m:ss · h:mm:ss)은 여기 넣지 않는다 — 형식을 지키며 무작위로 바꾼다(TIME_RE).
PROTECTED_RE = re.compile(
    "|".join(
        [
            # ISO 시각 전체: 2026-12-10T10:34:51+09:00 · …Z · 소수 초 포함.
            # 날짜 · 시각 · 시차를 한 덩어리로 지킨다.
            # 맨 앞에 둬야 날짜만 잡히고 뒤의 시각이 흩어지는 것을 막는다.
            r"(?:19|20)\d{2}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+\-]\d{2}:?\d{2})?",
            # 2026.12.09. · 2026-12-09 · 2026. 11. 11.
            r"(?:19|20)\d{2}\s?[.\-/]\s?\d{1,2}(?:\s?[.\-/]\s?\d{1,2})?\.?",
            r"(?:19|20)\d{2}년",  # 2026년
            r"\d{1,2}월",  # 12월
            r"\d{1,2}일",  # 9일
            r"\d{1,2}\.\d{1,2}\.(?!\d)",  # 12.09. (연도 없는 날짜)
            r"\b2\d(?:0[1-9]|1[0-2])\b",  # 2601 같은 연월 코드
            r"other_account_\d+",  # 이미 바뀐 계정 이름 번호는 다시 바꾸지 않는다
            r"example_\d+",  # 가짜 핸들 · 계정 쌍 번호
            r"UCfakeSubscriber\d+",  # 가짜 구독자 채널 번호
            r"\[구독자 \d+\]",  # 가짜 구독자 이름 번호
            r"샘플 제목 \d+",  # 가짜 긴 제목 번호
            r"000-000000-00000",  # 고정 가짜 계좌
            r"(?<=/)\d{5,6}(?![\d.])",  # 위키독스 쪽 id (URL 경로)
            r"(?<!\d)1000[1-3](?!\d)",  # 책 번호 10001–10003 (파일 이름 속도 포함)
            r"(?<!\d)(?:19|20)\d{6}(?!\d)",  # 20261209 같은 붙은 날짜(CSV 날짜 열)
            r"(?<![\d.:,/\-])\d{1,2}[/\-]\d{1,2}(?![\d.:,/\-])",  # 11/10 · 12-09 월일
        ]
    )
)
# 시각 모양: 13:53 · 0:45 · 1:02:33. 앞뒤에 숫자나 콜론이 붙지 않은 것만.
TIME_RE_SRC = r"(?<![\d:])\d{1,2}:\d{2}(?::\d{2})?(?![\d:])"
# 숫자 덩어리: 1,234 · 12.5 · 98765. 쉼표 · 소수점 모양은 그대로 둔다.
NUMBER_RE_SRC = r"\d+(?:,\d{3})*(?:\.\d+)?"
# 맞추는 순서: 보호 모양 → 시각 → 숫자. 보호 모양이 먼저 잡혀야 날짜 안의 숫자가 보존된다.
TOKEN_RE = re.compile(
    rf"(?P<keep>{PROTECTED_RE.pattern})|(?P<time>{TIME_RE_SRC})|(?P<num>{NUMBER_RE_SRC})"
)
# 식별자 모양(계정 · 게시물 · 토큰 조각). 대소문자와 숫자가 섞인 8자 이상, 숫자로 시작하지 않음.
# 이미 가짜인 접두어(FAKE · UCfake · example · other_account · REDACTED)는 뺀다.
ID_RE = re.compile(
    r"(?<![A-Za-z0-9_\-])(?![0-9])"
    r"(?=[A-Za-z0-9_\-]*[a-z])(?=[A-Za-z0-9_\-]*[A-Z])(?=[A-Za-z0-9_\-]*\d)"
    r"[A-Za-z0-9_\-]{8,}(?![A-Za-z0-9_\-])"
)
ID_SKIP_PREFIXES = ("FAKE", "UCfake", "example", "other_account", "REDACTED")
# 계정 쌍 「이름@이름」(점이 없는 것 — 이메일은 위에서 이미 가렸다)과 「@이름」(멘션 · 핸들).
HANDLE_PAIR_RE = re.compile(r"(?<![\w.+\-])([A-Za-z0-9_.\-]{3,})@([A-Za-z0-9_\-]{3,})(?![\w.\-])")
HANDLE_RE = re.compile(r"(?<![\w.+\-])@([A-Za-z0-9_\-]{4,})(?![\w.\-])")
# 가짜 식별자는 영문만 쓴다. 숫자가 없어야 숫자 바꾸기 단계가 다시 건드리지 않는다.
ID_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
QUOTED_RE = re.compile(r'"([^"]*)"')
# 다른 사람 계정 두 모양: 「<계정>님 외 N명」(좋아요) · `button "<이름>님"`(스토리 · 추천 계정).
# 이름 자리만 잡고(lookahead) 뒤의 「님 외 N명」 · 「님"」은 그대로 둔다.
ACCOUNT_SHAPES = (
    re.compile(r'(?P<name>[^\s"\'\[\]()<>]+)(?=님 외 \d+명)'),
    re.compile(r'button "(?P<name>[^"\n]+?)(?=님")'),
)
ACCOUNT_PREFIX = "other_account_"
# 정산 표의 은행 · 예금주 · 계좌 칸(가짜 고정 값). 숫자 바꾸기 뒤에 넣어야 0이 그대로 남는다.
FAKE_BANK = "가짜은행"
FAKE_HOLDER = "홍길동"
FAKE_ACCOUNT = "000-000000-00000"
ACCOUNT_CELL_RE = re.compile(r"^(?:\d{13}|\d{3}-\d{6}-\d{5})$")
BANK_CELL_RE = re.compile(r"^[가-힣]{2,8}$")
HOLDER_CELL_RE = re.compile(r"^[가-힣]{2,4}$")
# 스냅샷 칸 `   aaaa "값"` 과 본문 글자 한 줄 칸을 함께 다룬다.
SNAP_CELL_RE = re.compile(r'^(\s*\S+ ")([^"]*)(".*)$')
# 유튜브 「최근 구독자 수」 블록: 머리글 뒤 몇 줄을 구독자 칸으로 본다.
SUBSCRIBER_HEADER = "최근 구독자 수"
SUBSCRIBER_WINDOW = 24
CHANNEL_ID_RE = re.compile(r"(?<=youtube\.com/channel/)UC[A-Za-z0-9_-]+")
SUBSCRIBER_NAME_RE = re.compile(r"^(?:[A-Za-z0-9_.@-]{4,}|[A-Za-z0-9_.@-]+ \[[가-힣]+\])$")
# 인스타 좋아요 계정 링크: 링크 줄 다음 줄에 같은 이름의 글자 줄이 온다.
PROFILE_LINK_RE = re.compile(r'loc=href:/(?P<name>[^/\s"\]]+)/, url=\S*?instagram\.com/(?P=name)/')
PROFILE_TEXT_RE = re.compile(r'^\s*text "(?P<name>[^"]+)"\s*$')


def nfc(text: str) -> str:
    """유니코드를 NFC 로 맞춘다. 맥(NFD, 자모로 쪼개짐)과 리눅스(NFC) 글자를 같게 비교하려고 쓴다.

    Args:
        text: 맞출 글자.

    Returns:
        NFC 로 바뀐 글자.
    """
    return unicodedata.normalize("NFC", text)


def new_seed() -> int:
    """매번 새로 뽑는 난수 시드를 돌려준다. 코드에 고정하지 않고 저장도 하지 않는다.

    Returns:
        64비트 무작위 정수.
    """
    return secrets.randbits(64)


def _scramble_number(token: str, rng: random.Random) -> str:
    """숫자 덩어리의 숫자를 원래 숫자와 무관하게 0–9 로 뽑는다. 쉼표 · 소수점 · 자릿수 유지.

    정수 부분이 두 자리 이상이면 맨 앞 숫자만 1–9 로 뽑아 자릿수를 지킨다.

    Args:
        token: 숫자 덩어리(예: `1,234` · `12.5`).
        rng: 난수 생성기.

    Returns:
        같은 모양의 새 숫자 덩어리.
    """
    int_len = len(token.split(".")[0].replace(",", ""))
    chars: list[str] = []
    first = True
    for char in token:
        if char in DIGITS:
            choices = "123456789" if first and int_len >= 2 else DIGITS
            chars.append(rng.choice(choices))
            first = False
        else:
            chars.append(char)
    return "".join(chars)


def _scramble_time(token: str, rng: random.Random) -> str:
    """시각 모양을 형식을 지키며 바꾼다. 초 · 분(h:mm:ss 의 가운데) 은 00–59, 나머지는 자릿수 유지.

    Args:
        token: 시각 글자(예: `13:53` · `1:02:33`).
        rng: 난수 생성기.

    Returns:
        같은 모양의 새 시각 글자.
    """
    parts = token.split(":")
    last = len(parts) - 1
    out: list[str] = []
    for index, part in enumerate(parts):
        if index == last or (len(parts) == 3 and index == 1):
            out.append(f"{rng.randint(0, 59):02d}")
        else:
            out.append(_scramble_number(part, rng))
    return ":".join(out)


def scramble_digits(text: str, seed: int | None = None) -> str:
    """숫자를 원래 숫자와 무관한 무작위 숫자로 바꾼다. 날짜 · 연월 코드는 그대로, 시각은 형식 유지.

    같은 시드면 같은 결과가 나온다. 시드를 주지 않으면 `new_seed()` 로 새로 뽑는다.

    Args:
        text: 원본 글자.
        seed: 난수 시드. 없으면 매번 새로 뽑는다.

    Returns:
        글자 수 · 쉼표 · 소수점 · `%` · 날짜 모양이 유지된 글자.
    """
    rng = random.Random(new_seed() if seed is None else seed)

    def _sub(match: re.Match[str]) -> str:
        if match.group("keep") is not None:
            return match.group(0)
        if match.group("time") is not None:
            return _scramble_time(match.group(0), rng)
        return _scramble_number(match.group(0), rng)

    return TOKEN_RE.sub(_sub, text)


def redact_emails(text: str) -> str:
    """이메일 주소를 `user@example.com` 으로 바꾼다.

    Args:
        text: 원본 글자.

    Returns:
        이메일이 가려진 글자.
    """
    return EMAIL_RE.sub(FAKE_EMAIL, text)


def redact_terms(text: str, terms: list[str]) -> str:
    """목록의 문자열을 `REDACTED` 로 바꾼다. 대소문자까지 정확히 일치해야 한다.

    본문과 용어를 둘 다 NFC 로 맞춰 비교하므로 NFD(맥) 본문 안의 용어도 잡힌다.
    출력은 NFC 글자다.

    Args:
        text: 원본 글자.
        terms: 가릴 문자열 목록. 긴 것부터 바꾼다.

    Returns:
        용어가 가려진 글자.
    """
    result = nfc(text)
    for term in sorted((nfc(t) for t in terms if t), key=len, reverse=True):
        result = result.replace(term, "REDACTED")
    return result


def redact_accounts(text: str, mapping: dict[str, int]) -> str:
    """다른 사람 계정 이름을 `other_account_N` 으로 바꾼다.

    같은 이름은 같은 번호(`mapping` 에 기록)를 받는다. 「님 외 N명」 · `님"` 뒤 모양은 그대로 둔다.
    이미 `REDACTED` 이거나 `other_account_` 로 시작하는 이름은 건드리지 않는다.

    Args:
        text: 원본 글자.
        mapping: 이름 → 번호 사전. 여러 파일에 걸쳐 같이 쓰면 같은 이름이 같은 번호를 받는다.

    Returns:
        계정 이름이 가려진 글자.
    """

    def _sub(match: re.Match[str]) -> str:
        # 두 모양 모두 이름이 매치의 끝에 온다. 앞부분(button " 등)은 그대로 둔다.
        whole = match.group(0)
        name = nfc(match.group("name"))
        head = whole[: len(whole) - len(match.group("name"))]
        if name == "REDACTED" or name.startswith(ACCOUNT_PREFIX):
            return whole
        if name not in mapping:
            mapping[name] = len(mapping) + 1
        return f"{head}{ACCOUNT_PREFIX}{mapping[name]}"

    result = _redact_profile_links(nfc(text), mapping)
    for pattern in ACCOUNT_SHAPES:
        result = pattern.sub(_sub, result)
    return result


def _redact_profile_links(text: str, mapping: dict[str, int]) -> str:
    """프로필 링크(`loc=href:/이름/`)와 바로 다음 줄 글자(`text "이름"`)의 계정 이름을 가린다.

    링크 줄과 글자 줄의 이름이 같을 때만 바꾼다. 이름 번호는 `redact_accounts` 와 같은 사전을 쓴다.

    Args:
        text: NFC 로 맞춘 원본 글자.
        mapping: 이름 → 번호 사전.

    Returns:
        프로필 링크 계정 이름이 가려진 글자.
    """
    lines = text.split("\n")
    for i in range(len(lines) - 1):
        link = PROFILE_LINK_RE.search(lines[i])
        text_line = PROFILE_TEXT_RE.match(lines[i + 1])
        if not link or not text_line or text_line.group("name") != link.group("name"):
            continue
        name = link.group("name")
        if name == "REDACTED" or name.startswith(ACCOUNT_PREFIX):
            continue
        if name not in mapping:
            mapping[name] = len(mapping) + 1
        placeholder = f"{ACCOUNT_PREFIX}{mapping[name]}"
        lines[i] = lines[i].replace(name, placeholder)
        lines[i + 1] = lines[i + 1].replace(f'"{name}"', f'"{placeholder}"')
    return "\n".join(lines)


def _is_snap(lines: list[str]) -> bool:
    """스냅샷 형식(`aaaa "값"` 칸)인지 본다.

    Args:
        lines: 줄 목록.

    Returns:
        따옴표 칸 줄이 하나라도 있으면 참.
    """
    return any(SNAP_CELL_RE.match(line) for line in lines)


def _cell_value(line: str, snap: bool) -> str | None:
    """칸 하나의 값을 돌려준다. 빈 줄이거나 칸이 아니면 None.

    Args:
        line: 줄 글자.
        snap: 스냅샷 형식이면 참. 이때는 따옴표 안 값만 칸이다.

    Returns:
        칸 값 또는 None.
    """
    if snap:
        match = SNAP_CELL_RE.match(line)
        return match.group(2) if match else None
    value = line.strip()
    return value or None


def _set_cell(line: str, value: str, snap: bool) -> str:
    """칸 값을 바꾸고 들여쓰기 · 따옴표 · 뒤 꼬리는 그대로 둔다.

    Args:
        line: 줄 글자.
        value: 새 값.
        snap: 스냅샷 형식이면 참.

    Returns:
        값이 바뀐 줄.
    """
    if snap:
        match = SNAP_CELL_RE.match(line)
        if match:
            return f"{match.group(1)}{value}{match.group(3)}"
    indent = line[: len(line) - len(line.lstrip())]
    return f"{indent}{value}"


def redact_bank_cells(text: str) -> str:
    """정산 표의 「은행 · 계좌 · 예금주」 세 칸을 가짜 고정 값으로 바꾼다.

    계좌 모양(13자리 숫자 또는 `000-000000-00000` 모양) 칸을 찾고, 바로 앞 칸이 한글 은행 이름,
    바로 뒤 칸이 한글 이름일 때만 바꾼다. 숫자가 같은 다른 칸은 건드리지 않는다.

    Args:
        text: 숫자 바꾸기까지 끝난 글자.

    Returns:
        은행 · 계좌 · 예금주 칸이 가짜 값으로 바뀐 글자.
    """
    lines = text.split("\n")
    snap = _is_snap(lines)
    cells = [i for i, line in enumerate(lines) if _cell_value(line, snap) is not None]
    for pos in range(1, len(cells) - 1):
        account_i = cells[pos]
        bank_i, holder_i = cells[pos - 1], cells[pos + 1]
        account = _cell_value(lines[account_i], snap) or ""
        bank = _cell_value(lines[bank_i], snap) or ""
        holder = _cell_value(lines[holder_i], snap) or ""
        if not ACCOUNT_CELL_RE.match(account):
            continue
        if not (BANK_CELL_RE.match(bank) and HOLDER_CELL_RE.match(holder)):
            continue
        lines[bank_i] = _set_cell(lines[bank_i], FAKE_BANK, snap)
        lines[account_i] = _set_cell(lines[account_i], FAKE_ACCOUNT, snap)
        lines[holder_i] = _set_cell(lines[holder_i], FAKE_HOLDER, snap)
    return "\n".join(lines)


def redact_subscribers(text: str) -> str:
    """유튜브 「최근 구독자 수」 블록의 채널 주소와 이름을 가짜 값으로 바꾼다.

    채널 주소는 `UCfakeSubscriberNN`, 이름 칸은 `[구독자 N]` 으로.
    같은 채널 주소는 같은 번호를 받는다.

    Args:
        text: 숫자 바꾸기까지 끝난 글자.

    Returns:
        구독자 주소 · 이름이 가짜 값으로 바뀐 글자.
    """
    lines = text.split("\n")
    snap = _is_snap(lines)
    channel_no: dict[str, int] = {}
    name_count = 0
    block_end = -1
    for i, line in enumerate(lines):
        if SUBSCRIBER_HEADER in line:
            block_end = i + SUBSCRIBER_WINDOW
            continue
        if i > block_end:
            continue

        def _sub_channel(match: re.Match[str]) -> str:
            channel = match.group(0)
            if channel not in channel_no:
                channel_no[channel] = len(channel_no) + 1
            return f"UCfakeSubscriber{channel_no[channel]:02d}"

        new_line = CHANNEL_ID_RE.sub(_sub_channel, line)
        value = _cell_value(new_line, snap)
        if value is not None and SUBSCRIBER_NAME_RE.match(value):
            name_count += 1
            new_line = _set_cell(new_line, f"[구독자 {name_count}]", snap)
        lines[i] = new_line
    return "\n".join(lines)


def _fake_id(rng: random.Random, length: int) -> str:
    """식별자 모양의 가짜 값(`FAKE` + 무작위 영문 · 숫자)을 만든다.

    Args:
        rng: 난수 생성기.
        length: 원래 식별자 글자 수. 같은 길이로 맞춘다(최소 8).

    Returns:
        `FAKE` 로 시작하는 가짜 식별자.
    """
    body = "".join(rng.choice(ID_ALPHABET) for _ in range(max(length, 8) - 4))
    return f"FAKE{body}"


def _next_example(mapping: dict[str, str]) -> str:
    """계정 쌍 · 핸들에 쓸 다음 `example_N` 을 돌려준다. 두 모양이 번호를 같이 쓴다.

    Args:
        mapping: 지금까지의 사전. 「pair:」 「handle:」 키 개수로 번호를 정한다.

    Returns:
        `example_N` 글자(N 은 1부터).
    """
    used = sum(1 for key in mapping if key.startswith(("pair:", "handle:")))
    return f"example_{used + 1}"


def redact_identifiers(text: str, mapping: dict[str, str], rng: random.Random) -> str:
    """계정 · 게시물 · 토큰 모양의 식별자를 가짜 값으로 바꾼다.

    대상: 숫자와 대소문자가 섞인 8자 이상 조각(`DgsNMr…` · CDN 서명 토큰 · 재생 목록 id),
    「이름@이름」 쌍, 「@이름」 핸들. 점이 있는 것(도메인 · 이메일)과 가짜인 것은 건드리지 않는다.
    같은 원래 값은 같은 가짜 값을 받는다(`mapping` 에 기록).

    Args:
        text: 바꿀 글자.
        mapping: 원래 값 → 가짜 값 사전. 파일들 사이에서 같이 쓰면 같은 값이 같은 가짜 값을 받는다.
        rng: 가짜 값을 만들 난수 생성기.

    Returns:
        식별자가 가짜 값으로 바뀐 글자.
    """

    def _is_skipped(name: str) -> bool:
        return name.startswith(ID_SKIP_PREFIXES)

    def _id_sub(match: re.Match[str]) -> str:
        token = match.group(0)
        if _is_skipped(token):
            return token
        if token not in mapping:
            mapping[token] = _fake_id(rng, len(token))
        return mapping[token]

    def _pair_sub(match: re.Match[str]) -> str:
        whole = match.group(0)
        if _is_skipped(match.group(1)) or _is_skipped(match.group(2)):
            return whole
        key = f"pair:{whole}"
        if key not in mapping:
            mapping[key] = _next_example(mapping)
        return mapping[key]

    def _handle_sub(match: re.Match[str]) -> str:
        name = match.group(1)
        if _is_skipped(name):
            return match.group(0)
        key = f"handle:{name}"
        if key not in mapping:
            mapping[key] = _next_example(mapping)
        return f"@{mapping[key]}"

    result = HANDLE_PAIR_RE.sub(_pair_sub, text)
    result = HANDLE_RE.sub(_handle_sub, result)
    return ID_RE.sub(_id_sub, result)


def _hangul_count(text: str) -> int:
    """한글 음절 개수를 센다.

    Args:
        text: 세어 볼 글자.

    Returns:
        한글 음절(가-힣) 개수.
    """
    return sum("가" <= char <= "힣" for char in text)


def redact_long_titles(text: str) -> str:
    """한글 20자 이상인 줄 · 따옴표 문자열을 `샘플 제목 N` 으로 바꾼다.

    따옴표가 있는 줄은 긴 따옴표 문자열만 바꾸고, 따옴표 밖 글자도 길면 줄 본문 전체를 바꾼다.
    따옴표가 없는 긴 줄은 들여쓰기만 남기고 줄 본문 전체를 바꾼다. 짧은 UI 라벨은 그대로 둔다.

    Args:
        text: 원본 글자.

    Returns:
        긴 제목이 샘플 이름으로 바뀐 글자. 순번은 파일(글자) 안에서 1부터 센다.
    """
    counter = 0
    out_lines: list[str] = []
    for line in text.split("\n"):
        if _hangul_count(line) < LONG_TITLE_MIN_HANGUL:
            out_lines.append(line)
            continue

        if '"' in line:

            def _replace_quoted(match: re.Match[str]) -> str:
                nonlocal counter
                if _hangul_count(match.group(1)) < LONG_TITLE_MIN_HANGUL:
                    return match.group(0)
                counter += 1
                return f'"샘플 제목 {counter}"'

            new_line = QUOTED_RE.sub(_replace_quoted, line)
            unquoted = QUOTED_RE.sub("", line)
            if _hangul_count(unquoted) < LONG_TITLE_MIN_HANGUL:
                out_lines.append(new_line)
                continue
            line = new_line

        counter += 1
        indent = line[: len(line) - len(line.lstrip())]
        out_lines.append(f"{indent}샘플 제목 {counter}")
    return "\n".join(out_lines)


def load_terms(path: Path) -> list[str]:
    """용어 목록 파일을 읽는다. 파일이 없으면 빈 목록이다.

    Args:
        path: 한 줄에 용어 하나가 적힌 파일 경로.

    Returns:
        공백을 뗀 용어 목록(빈 줄 제외).
    """
    if not path.is_file():
        return []
    return [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def transform(
    text: str,
    terms: list[str],
    accounts: dict[str, int] | None = None,
    ids: dict[str, str] | None = None,
    seed: int | None = None,
) -> str:
    """전체 변환 순서를 적용한다. 용어 · 이메일 · 계정을 먼저 가리고 숫자를 바꾼 뒤,
    은행 · 계좌 · 예금주 칸과 구독자 칸, 식별자를 가짜 값으로 바꾸고 제목을 가린다.

    Args:
        text: 원본 글자.
        terms: 가릴 용어 목록.
        accounts: 계정 이름 → 번호 사전. 파일들 사이에서 같이 쓴다. 없으면 새로 만든다.
        ids: 원래 식별자 → 가짜 식별자 사전. 파일들 사이에서 같이 쓴다. 없으면 새로 만든다.
        seed: 숫자 난수 시드. 없으면 매번 새로 뽑는다.

    Returns:
        가짜 표본 글자.
    """
    result = redact_terms(text, terms)
    result = redact_emails(result)
    result = redact_accounts(result, {} if accounts is None else accounts)
    result = scramble_digits(result, seed)
    result = redact_bank_cells(result)
    result = redact_subscribers(result)
    id_map: dict[str, str] = {} if ids is None else ids
    rng = random.Random(seed)
    result = redact_identifiers(result, id_map, rng)
    return redact_long_titles(result)


def _cap_size(text: str) -> str:
    """2MB 를 넘는 표본은 앞쪽 2,000줄만 남긴다.

    Args:
        text: 표본 글자.

    Returns:
        크기 제한을 지킨 글자.
    """
    if len(text.encode("utf-8")) <= MAX_BYTES:
        return text
    return "\n".join(text.split("\n")[:MAX_LINES])


def main() -> None:
    """원본 날짜 폴더의 사이트별 `*.txt` 를 가짜 표본으로 쓴다.

    시드는 실행마다 새로 뽑는다(`--seed` 로 고정할 수 있다). 시드는 어디에도 저장하지 않는다.
    파일마다 시드를 따로 뽑아 파일끼리 같은 난수 순서가 겹치지 않게 한다.
    """
    parser = argparse.ArgumentParser(description="실데이터 원본을 가짜 수치 표본으로 바꾼다.")
    parser.add_argument("--src", type=Path, required=True, help="원본 날짜 폴더")
    parser.add_argument("--out", type=Path, required=True, help="표본을 쓸 폴더")
    parser.add_argument("--terms", type=Path, default=TERMS_PATH, help="가릴 용어 목록 파일")
    parser.add_argument("--seed", type=int, default=None, help="난수 시드(저장 안 함)")
    args = parser.parse_args()

    terms = load_terms(args.terms)
    master = random.Random(new_seed() if args.seed is None else args.seed)
    accounts: dict[str, int] = {}
    ids: dict[str, str] = {}
    written = 0
    for site in SITES:
        site_src = args.src / site
        if not site_src.is_dir():
            continue
        for src_file in sorted(site_src.rglob("*.txt")):
            rel = src_file.relative_to(args.src)
            text = transform(
                src_file.read_text(encoding="utf-8"),
                terms,
                accounts,
                ids,
                seed=master.getrandbits(64),
            )
            dest = args.out / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(_cap_size(text), encoding="utf-8")
            written += 1
    print(f"표본 {written}개 파일 작성 (용어 {len(terms)}개 적용)")


if __name__ == "__main__":
    main()
