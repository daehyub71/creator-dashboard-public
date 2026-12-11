"""저장소에 실데이터 흔적이 들어갔는지 검사하는 스크립트.

검사 대상은 `git ls-files -co --exclude-standard` 결과다. 이메일 주소 패턴,
`.env` 값 포함 여부, 2MB 를 넘는 파일을 본다. 값 자체는 출력하지 않고 키 이름만 낸다.
"""

import fnmatch
import json
import re
import subprocess
import sys
import unicodedata
from collections.abc import Collection, Sequence
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import make_fixtures  # noqa: E402

from collector.config import Paths  # noqa: E402

# 가림 목록: 실데이터 단어를 한 줄에 하나씩 적은 저장소 밖 파일(값은 이 스크립트에 적지 않는다).
REDACT_TERMS_FILE = Path.home() / ".cache" / "creator-dashboard" / "redact_terms.txt"
# 가림 목록 · 실제 식별자 검사에서 빼는 경로 — 문서 · CLAUDE.md(저장소 이름).
# 사이트 변수 검사는 이 목록을 쓰지 않는다(모든 파일).
# 계정 설정(sites/*/site.json)은 이제 변수(「{이름}」)만 담으므로 빼지 않는다(SPEC D15).
REDACT_ALLOWED_GLOBS = ("docs/*", "CLAUDE.md")
# 로컬 사이트 변수 실제 값 파일(저장소 밖). 없으면 이 검사는 건너뛴다.
SITE_VARS_FILE = Paths.default().site_vars
# 너무 짧은 실제 값은 우연히 본문에 들어 있을 수 있어 검사에서 뺀다.
MIN_SITE_VAR_LEN = 4
# 실제 식별자 검사의 원본 폴더 — 없으면 이 검사는 건너뛴다. 테스트는 이 값을 바꿔 쓴다.
RAW_ROOT = Path.home() / ".cache" / "creator-dashboard" / "raw"
YOUTUBE_ID_RE = re.compile(r"[A-Za-z0-9_-]{11}")
CHANNEL_ID_RE = re.compile(r"UC[A-Za-z0-9_-]{6,}")
INSTAGRAM_CODE_RE = re.compile(r"/(?:p|reel)/([A-Za-z0-9_-]+)/?")
# 너무 짧은 값은 우연히 본문에 들어 있을 수 있어 실제 식별자 후보에서 뺀다.
MIN_REAL_ID_LEN = 6
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
ALLOWED_EMAILS = {"noreply@anthropic.com"}
ALLOWED_EMAIL_DOMAINS = ("example.com", "example.org", "users.noreply.github.com")
MIN_ENV_VALUE_LEN = 6
MAX_BYTES = 2 * 1024 * 1024
LARGE_FILE_ALLOWED_GLOB = "docs/images/*.png"
# 인스타 표본의 다른 사람 계정 모양「<계정>님 외 N명」. 계정 이름 자리만 잡는다.
INSTAGRAM_ACCOUNT_RE = re.compile(r'[^\s"\'\[\]()<>]+(?=님 외 \d+명)')
ACCOUNT_ALLOWED_PREFIX = "other_account_"


def nfc(text: str) -> str:
    """유니코드를 NFC 로 맞춘다. 맥(NFD) 본문과 NFC 찾을 값을 같게 비교하려고 쓴다.

    Args:
        text: 맞출 글자.

    Returns:
        NFC 로 바뀐 글자.
    """
    return unicodedata.normalize("NFC", text)


def find_unredacted_accounts(text: str) -> int:
    """「<계정>님 외 N명」에서 가리지 않은 계정 이름의 개수를 돌려준다. 이름은 돌려주지 않는다.

    `other_account_` 로 시작하거나 `REDACTED` 인 이름은 가린 것으로 본다.

    Args:
        text: 검사할 파일 내용.

    Returns:
        가려지지 않은 계정 이름 개수.
    """
    count = 0
    for match in INSTAGRAM_ACCOUNT_RE.finditer(nfc(text)):
        name = match.group(0)
        if name == "REDACTED" or name.startswith(ACCOUNT_ALLOWED_PREFIX):
            continue
        count += 1
    return count


def find_bank_cell_problems(text: str) -> int:
    """정산 표의 「은행 · 계좌 · 예금주」 세 칸 중 가짜 값이 아닌 묶음 개수를 돌려준다.

    `make_fixtures` 와 같은 모양 규칙(계좌 칸 앞뒤가 한글 칸)으로 찾는다. 값은 돌려주지 않는다.

    Args:
        text: 검사할 파일 내용.

    Returns:
        가짜 고정 값이 아닌 세 칸 묶음의 개수.
    """
    lines = text.split("\n")
    snap = make_fixtures._is_snap(lines)
    cells = [
        make_fixtures._cell_value(line, snap)
        for line in lines
        if make_fixtures._cell_value(line, snap) is not None
    ]
    count = 0
    for pos in range(1, len(cells) - 1):
        bank, account, holder = cells[pos - 1], cells[pos], cells[pos + 1]
        if not make_fixtures.ACCOUNT_CELL_RE.match(account or ""):
            continue
        if not (
            make_fixtures.BANK_CELL_RE.match(bank or "")
            and make_fixtures.HOLDER_CELL_RE.match(holder or "")
        ):
            continue
        if (
            bank != make_fixtures.FAKE_BANK
            or account != make_fixtures.FAKE_ACCOUNT
            or holder != make_fixtures.FAKE_HOLDER
        ):
            count += 1
    return count


def find_real_channel_urls(text: str) -> int:
    """`/channel/UC…` 주소 중 예시(`UCfake…` · `UCexample…`)가 아닌 개수를 돌려준다.

    Args:
        text: 검사할 파일 내용.

    Returns:
        예시가 아닌 채널 주소 개수.
    """
    count = 0
    for match in make_fixtures.CHANNEL_ID_RE.finditer(nfc(text)):
        channel = match.group(0)
        if not channel.startswith(("UCfake", "UCexample")):
            count += 1
    return count


def find_emails(text: str) -> list[str]:
    """허용 목록에 없는 이메일 주소를 찾는다.

    Args:
        text: 검사할 파일 내용.

    Returns:
        허용되지 않은 이메일 주소 목록. 값은 호출하는 쪽에서 출력하지 않는다.
    """
    found: list[str] = []
    for match in EMAIL_RE.findall(text):
        address = match.lower()
        domain = address.rsplit("@", 1)[1]
        if address in ALLOWED_EMAILS:
            continue
        if any(
            domain == allowed or domain.endswith("." + allowed)
            for allowed in ALLOWED_EMAIL_DOMAINS
        ):
            continue
        found.append(address)
    return found


def find_env_values(text: str, env: dict[str, str]) -> list[str]:
    """`.env` 값(6자 이상)이 텍스트에 들어 있는 키 이름을 찾는다.

    Args:
        text: 검사할 파일 내용.
        env: `.env` 에서 읽은 키와 값.

    Returns:
        값이 발견된 키 이름 목록. 값 자체는 돌려주지 않는다.
    """
    body = nfc(text)
    return [
        key
        for key, value in env.items()
        if len(value) >= MIN_ENV_VALUE_LEN and nfc(value) in body
    ]


def parse_env(text: str) -> dict[str, str]:
    """`.env` 형식 텍스트를 사전으로 바꾼다.

    Args:
        text: `KEY=VALUE` 줄로 된 내용. `#` 주석과 빈 줄은 무시한다.

    Returns:
        키와 값(양쪽 따옴표 제거)의 사전.
    """
    result: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        result[key.strip()] = value
    return result


def load_redact_terms(path: Path) -> list[str]:
    """가림 목록 파일을 읽는다. 빈 줄과 `#` 으로 시작하는 줄은 뺀다. 파일이 없으면 빈 목록.

    Args:
        path: 가림 목록 파일 경로.

    Returns:
        가림 단어 목록(앞뒤 공백 제거).
    """
    if not path.is_file():
        return []
    terms: list[str] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        term = raw.strip()
        if term and not term.startswith("#"):
            terms.append(term)
    return terms


def find_redact_lines(text: str, terms: Sequence[str]) -> list[int]:
    """가림 단어가 들어 있는 줄 번호(1부터)를 돌려준다. 단어 자체는 돌려주지 않는다.

    Args:
        text: 검사할 파일 내용.
        terms: 가림 단어 목록.

    Returns:
        단어가 나온 줄 번호 목록.
    """
    if not terms:
        return []
    wanted = [nfc(term) for term in terms]
    return [
        number
        for number, line in enumerate(nfc(text).splitlines(), start=1)
        if any(term in line for term in wanted)
    ]


def _walk_ids(node: object, out: set[str]) -> None:
    """JSON 을 재귀로 훑어 「videoId」「id」 값 중 유튜브 영상 id 모양인 것을 모은다.

    Args:
        node: 훑을 JSON 값.
        out: 모을 집합.
    """
    if isinstance(node, dict):
        for key, value in node.items():
            if (
                key in ("videoId", "id")
                and isinstance(value, str)
                and YOUTUBE_ID_RE.fullmatch(value)
            ):
                out.add(value)
            _walk_ids(value, out)
    elif isinstance(node, list):
        for item in node:
            _walk_ids(item, out)


def _analytics_video_ids(body: dict[str, Any], out: set[str]) -> None:
    """분석 보고서의 「video」 열(첫 열인 경우가 많다) 값을 모은다.

    Args:
        body: 분석 보고서 응답(columnHeaders · rows).
        out: 모을 집합.
    """
    headers = body.get("columnHeaders")
    rows = body.get("rows")
    if not isinstance(headers, list) or not isinstance(rows, list):
        return
    names = [header.get("name") if isinstance(header, dict) else None for header in headers]
    if "video" not in names:
        return
    column = names.index("video")
    for row in rows:
        if isinstance(row, list) and len(row) > column:
            value = row[column]
            if isinstance(value, str) and YOUTUBE_ID_RE.fullmatch(value):
                out.add(value)


def _load_json(path: Path) -> object:
    """JSON 파일을 읽는다. 읽을 수 없거나 JSON 이 아니면 None."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def load_site_var_values(path: Path) -> list[tuple[str, str]]:
    """로컬 사이트 변수 파일에서 (「사이트.변수」 이름, 실제 값) 목록을 만든다.

    파일이 없거나 모양이 다르면 빈 목록. 값은 호출하는 쪽에서 출력하지 않는다.

    Args:
        path: 로컬 사이트 변수 파일 경로.

    Returns:
        이름과 실제 값의 목록. 길이가 `MIN_SITE_VAR_LEN` 미만인 값은 뺀다.
    """
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        print("site_vars.json 을 읽지 못함 — 사이트 변수 값 검사 건너뜀")
        return []
    if not isinstance(data, dict):
        return []
    pairs: list[tuple[str, str]] = []
    for site, values in data.items():
        if not isinstance(values, dict):
            continue
        for name, value in values.items():
            if isinstance(value, str) and len(value) >= MIN_SITE_VAR_LEN:
                pairs.append((f"{site}.{name}", value))
    return pairs


TOKEN_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._-")
REPO_PATH_AFTER_RE = re.compile(r"/[A-Za-z0-9._-]+")


def is_github_repo_path(body: str, start: int, end: int) -> bool:
    """글자 구간이 깃허브 저장소 경로(`<계정>/<저장소>`) 또는 `github.com/<계정>` 의 일부인지 본다.

    구간을 감싼 식별자 낱말을 기준으로 본다. `github.com/` 뒤이거나, 낱말 뒤에 `/<이름>` 이
    이어지고 낱말 앞이 `/` 가 아닐 때(`instagram.com/…` · `wikidocs.net/book/…` 제외)만 참이다.
    계정 이름 자체는 코드에 적지 않고 모양 규칙으로만 판정한다(T7-14).

    Args:
        body: 검사할 본문(NFC).
        start: 찾은 글자의 시작 위치.
        end: 찾은 글자의 끝 위치(배타).

    Returns:
        저장소 경로 안의 글자이면 참.
    """
    left = start
    while left > 0 and body[left - 1] in TOKEN_CHARS:
        left -= 1
    right = end
    while right < len(body) and body[right] in TOKEN_CHARS:
        right += 1
    before = body[:left]
    if before.endswith("github.com/"):
        return True
    if before.endswith("/") or before.endswith("@"):
        return False
    return REPO_PATH_AFTER_RE.match(body, right) is not None


def find_site_var_hits(text: str, site_values: Sequence[tuple[str, str]]) -> list[str]:
    """텍스트에 들어 있는 사이트 변수 실제 값의 「사이트.변수」 이름을 돌려준다.

    값 자체는 돌려주지 않는다.

    Args:
        text: 검사할 파일 내용.
        site_values: `load_site_var_values` 의 결과.

    Returns:
        값이 들어 있는 변수 이름 목록.
    """
    body = nfc(text)
    hits: list[str] = []
    for label, value in site_values:
        needle = nfc(value)
        for match in re.finditer(re.escape(needle), body):
            if not is_github_repo_path(body, match.start(), match.end()):
                hits.append(label)
                break
    return hits


def load_real_ids(raw_root: Path) -> set[str]:
    """원본 폴더에서 실제 식별자(인스타 게시물 코드 · 유튜브 영상 id · 채널 id)를 모은다.

    폴더가 없으면 빈 집합. 값은 호출하는 쪽에서 출력하지 않는다.

    Args:
        raw_root: 원본 루트(날짜 폴더들을 담는 곳).

    Returns:
        길이 `MIN_REAL_ID_LEN` 이상인 식별자 집합.
    """
    found: set[str] = set()
    if not raw_root.is_dir():
        return found
    for posts in raw_root.glob("*/instagram/posts.json"):
        data = _load_json(posts)
        if not isinstance(data, list):
            continue
        for item in data:
            href = item.get("href") if isinstance(item, dict) else None
            if isinstance(href, str):
                match = INSTAGRAM_CODE_RE.search(href)
                if match:
                    found.add(match.group(1))
    for api_file in raw_root.glob("*/youtube/api/*.json"):
        doc = _load_json(api_file)
        if not isinstance(doc, dict):
            continue
        body = doc.get("body")
        if not isinstance(body, dict):
            continue
        videos: set[str] = set()
        _walk_ids(body, videos)
        _analytics_video_ids(body, videos)
        found.update(videos)
        if api_file.name == "channels.json":
            items = body.get("items")
            for item in items if isinstance(items, list) else []:
                channel = item.get("id") if isinstance(item, dict) else None
                if isinstance(channel, str) and CHANNEL_ID_RE.fullmatch(channel):
                    found.add(channel)
    return {value for value in found if len(value) >= MIN_REAL_ID_LEN}


def find_real_id_lines(text: str, real_ids: Collection[str]) -> list[int]:
    """실제 식별자가 들어 있는 줄 번호(1부터)를 돌려준다. 식별자 자체는 돌려주지 않는다.

    Args:
        text: 검사할 파일 내용.
        real_ids: 실제 식별자 집합.

    Returns:
        식별자가 나온 줄 번호 목록.
    """
    if not real_ids:
        return []
    return [
        number
        for number, line in enumerate(text.splitlines(), start=1)
        if any(real_id in line for real_id in real_ids)
    ]


def check_file(
    path: Path,
    root: Path,
    env: dict[str, str],
    redact_terms: Sequence[str] = (),
    real_ids: Collection[str] = (),
    site_values: Sequence[tuple[str, str]] = (),
) -> list[str]:
    """파일 하나를 검사해 문제 메시지 목록을 돌려준다.

    Args:
        path: 검사할 파일의 절대 경로.
        root: 저장소 루트. 메시지의 상대 경로 기준이다.
        env: `.env` 에서 읽은 키와 값.
        redact_terms: 가림 목록 단어. `REDACT_ALLOWED_GLOBS` 경로는 이 검사에서 뺀다.
        real_ids: 실제 식별자 집합(원본 폴더에서 읽은 값). 같은 허용 목록 규칙을 따른다.
        site_values: 로컬 사이트 변수의 (이름, 실제 값) 목록. 같은 허용 목록 규칙을 따른다.

    Returns:
        문제 메시지 목록. 이상이 없으면 빈 목록.
    """
    rel = path.relative_to(root).as_posix()
    problems: list[str] = []

    size = path.stat().st_size
    if size > MAX_BYTES and not fnmatch.fnmatchcase(rel, LARGE_FILE_ALLOWED_GLOB):
        problems.append(f"{rel}: 2MB 초과 파일 ({size} bytes)")

    try:
        text = path.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        return problems  # 바이너리는 내용 검사를 건너뛴다

    email_count = len(find_emails(text))
    if email_count:
        problems.append(f"{rel}: 이메일 주소 패턴 {email_count}건 발견 (값은 출력하지 않음)")
    if "instagram" in rel:
        account_count = find_unredacted_accounts(text)
        if account_count:
            problems.append(
                f"{rel}: 인스타 표본에 가리지 않은 계정 이름 {account_count}건 "
                "(이름은 출력하지 않음)"
            )
    for key in find_env_values(text, env):
        problems.append(f"{rel}: .env 의 {key} 값 발견")
    if rel.startswith("tests/fixtures/"):
        bank_count = find_bank_cell_problems(text)
        if bank_count:
            problems.append(
                f"{rel}: 정산 표 은행 · 계좌 · 예금주 칸이 가짜 고정 값이 아님 "
                f"{bank_count}건 (값은 출력하지 않음)"
            )
        if "/youtube/" in rel:
            channel_count = find_real_channel_urls(text)
            if channel_count:
                problems.append(
                    f"{rel}: 유튜브 표본의 채널 주소가 예시(UCfake… · UCexample…)가 아님 "
                    f"{channel_count}건 (주소는 출력하지 않음)"
                )
    if not any(fnmatch.fnmatchcase(rel, glob) for glob in REDACT_ALLOWED_GLOBS):
        for number in find_redact_lines(text, redact_terms):
            problems.append(f"{rel}:{number}: 가림 목록 단어")
        for number in find_real_id_lines(text, real_ids):
            problems.append(f"{rel}:{number}: 실제 식별자")
    # 사이트 변수 실제 값은 문서 · README · CLAUDE.md 를 포함해 모든 파일에서 본다(허용 목록 없음).
    for label in find_site_var_hits(text, site_values):
        problems.append(f"{rel}: 로컬 사이트 변수 {label} 의 실제 값 발견 (값은 출력하지 않음)")
    return problems


def main() -> int:
    """저장소 추적 파일 전체를 검사한다.

    Returns:
        흔적이 없으면 0, 발견되면 1.
    """
    listed = subprocess.run(
        ["git", "ls-files", "-co", "--exclude-standard"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if listed.returncode != 0:
        print("git ls-files 실패 — 검사할 파일 목록을 얻지 못함")
        return 1

    env_path = ROOT / ".env"
    env = parse_env(env_path.read_text(encoding="utf-8")) if env_path.is_file() else {}
    if not env:
        print(".env 없음 또는 비어 있음 — 값 검사 건너뜀")

    redact_terms = load_redact_terms(REDACT_TERMS_FILE)
    # 본인 공개 콘텐츠(게시물 코드 · 영상 id)는 비공개 저장소 표본에 있어도 된다(12-10 사용자 결정).
    # 함수(load_real_ids)는 남겨 두고, 다시 켜려면 아래를 load_real_ids(RAW_ROOT) 로.
    real_ids: set[str] = set()
    site_values = load_site_var_values(SITE_VARS_FILE)
    if site_values:
        print(f"로컬 사이트 변수 {len(site_values)}개 대조")

    problems: list[str] = []
    checked = 0
    for line in listed.stdout.splitlines():
        path = ROOT / line
        if not path.is_file():
            continue
        checked += 1
        problems.extend(check_file(path, ROOT, env, redact_terms, real_ids, site_values))

    for problem in problems:
        print(problem)
    if problems:
        print(f"실데이터 흔적 {len(problems)}건")
        return 1
    print(f"검사 {checked}개 파일 — 흔적 없음")
    return 0


if __name__ == "__main__":
    sys.exit(main())
