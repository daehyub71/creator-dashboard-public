"""bookk 추출기 — 저자 수익 건별 내역 · 총 수익액 · 건수 (여러 쪽).

읽는 구조
- 총 수익액 : deposit 텍스트 파일의 「총991,382원」 한 줄. 필수.
- 건수 : deposit 텍스트 파일의 「저자 수익내역N건」 줄(N). 필수.
  실제로 읽은 건 수와 맞아야 한다.
- 건별 내역 : deposit · deposit_p2 … deposit_p5 의 snapshot 글자(text 노드) 순서를 이어 붙인다.
  쪽마다 20건이고 최신순이다. 매니페스트에 없거나 ok 가 아닌 쪽은 건너뛴다.
  0건인 쪽은 정상이다.
  한 건은 「N월 N일」 날짜 글자로 시작하고, 번호 · 상태 · 도서명 · 서점 · 「N 건」 ·
  「각 단가 원」 · 총수익액 「원」 · 상태 순이다. 날짜 바로 다음에 연도 글자(「YYYY년」)가
  있으면 그 연도를 쓰고(실제 화면), 없을 때만 아래 규칙으로 정한다.
  상태 글자가 두 번 나오는 곳(번호 옆, 맨 끝)까지를 한 건으로 묶는다.
  도서명 바로 다음 글자가 서점이고, 그 뒤 두 번째 도서명 줄은 버린다.
- 텍스트와 snapshot 의 숫자는 서로 다르게 보일 수 있다(같은 화면을 다른 방식으로 옮긴 글자).
  총액은 텍스트, 건은 snapshot 에서 읽는다.

연도 규칙 (화면에 연도가 없을 때만, 목록은 최신순)
- 처음 기준 연도는 모은 날의 연도. 첫 건의 월이 모은 달보다 크면 작년부터 시작한다.
- 위에서 아래로 내려가며 건의 월이 바로 앞 건의 월보다 커지면(01월 → 12월) 연도를 한 해 내린다.

종이/전자 구분(format) 은 화면 글자에 없어 지표 차원에 넣지 않는다(fixture 기준 확인).

지표 (ref_date 는 건의 날짜 또는 모은 날)
- sales.bookk.revenue_krw — 건별 총수익액, dims entry · book · store · status
- sales.bookk.units — 건별 정산 건수, 같은 dims
- sales.bookk.unit_price_krw — 건별 단가, 같은 dims
- sales.bookk.revenue_total — 총 수익액(모은 날)
- sales.bookk.entry_count — 건 수(모은 날, 헤드라인 N). 건이 없어도 총액이 있으면 정상이다.

entry 는 「YYYY-MM-DD#n」 (같은 날짜 안의 n 번째, 1부터, 쪽이 바뀌어도 이어 센다).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date
from typing import Any

from collector import textkit
from collector.types import LayoutChanged, Metric, RawBundle

PAGE = "deposit"
EXTRA_PAGES = ("deposit_p2", "deposit_p3", "deposit_p4", "deposit_p5")
_DATE = re.compile(r"^(\d{1,2})월 (\d{1,2})일$")
_YEAR = re.compile(r"^(\d{4})년$")
_STATUS = {"정산대기": "pending", "정산완료": "done"}
_NUMBER = re.compile(r"^[\d,.]+$")
_TOTAL = re.compile(r"^총\s*\d[\d,]*\s*원$")
_HEADLINE = re.compile(r"^저자 수익내역\s*(\d[\d,]*)\s*건$")


def _leaves(source: str) -> list[str]:
    """snapshot 의 text 노드 글자를 문서 순서대로 모은다(빈 글자 제외)."""
    found = re.findall(r'^\s*text "(.*)"$', source, flags=re.MULTILINE)
    return [s.strip() for s in found if s.strip()]


def _is_number(text: str) -> bool:
    """숫자 글자(「1,234」「6」)인지."""
    return bool(_NUMBER.fullmatch(text)) and any(ch.isdigit() for ch in text)


def _page_ok(bundle: RawBundle, page_id: str) -> bool:
    """매니페스트에 그 쪽이 있고 상태가 ok 인지."""
    pages: Any = bundle.manifest.get("pages", [])
    if not isinstance(pages, list):
        return False
    return any(
        isinstance(p, Mapping) and p.get("id") == page_id and p.get("status") == "ok" for p in pages
    )


def _chunks(leaves: list[str]) -> list[list[str]]:
    """날짜 글자부터 두 번째 상태 글자까지를 한 건으로 자른다."""
    starts = [i for i, s in enumerate(leaves) if _DATE.fullmatch(s)]
    out: list[list[str]] = []
    for n, start in enumerate(starts):
        end = starts[n + 1] if n + 1 < len(starts) else len(leaves)
        chunk = leaves[start:end]
        status_at = [i for i, s in enumerate(chunk) if s in _STATUS]
        if len(status_at) < 2:
            raise LayoutChanged(f"{PAGE}: 건 끝의 상태 글자가 없음")
        out.append(chunk[: status_at[1] + 1])
    return out


def _assign_dates(obs: date, chunks: list[list[str]]) -> list[date]:
    """최신순 건들에 연도를 붙인다. 규칙은 모듈 설명의 「연도 규칙」을 따른다."""
    months_days: list[tuple[int, int]] = []
    shown: list[int | None] = []
    for chunk in chunks:
        found = _DATE.fullmatch(chunk[0])
        if found is None:  # _chunks 가 날짜로 시작하게 자르므로 여기 올 일은 없다
            raise LayoutChanged(f"{PAGE} 건: 날짜 글자 모양이 다름")
        months_days.append((int(found.group(1)), int(found.group(2))))
        year_match = _YEAR.fullmatch(chunk[1]) if len(chunk) > 1 else None
        shown.append(int(year_match.group(1)) if year_match else None)

    year = obs.year
    if months_days and months_days[0][0] > obs.month:
        year -= 1  # 첫 건이 모은 달보다 뒤 달이면 작년 건이다
    out: list[date] = []
    prev_month: int | None = None
    for (month, day), shown_year in zip(months_days, shown, strict=True):
        if shown_year is not None:
            year = shown_year  # 화면에 보이는 연도가 우선 — 이후 추정도 이 연도에서 이어 간다
        elif prev_month is not None and month > prev_month:
            year -= 1  # 최신순에서 월이 커졌다 = 연도가 넘어갔다
        prev_month = month
        try:
            out.append(date(year, month, day))
        except ValueError as exc:
            raise LayoutChanged(f"{PAGE} 건: 날짜가 맞지 않음") from exc
    return out


def _entry(chunk: list[str], entry_date: date, serial: int, bundle: RawBundle) -> list[Metric]:
    """건 한 개 → 지표 목록. 도서명 · 총수익액이 없으면 LayoutChanged."""
    where = f"{PAGE} 건"
    statuses = [i for i, s in enumerate(chunk) if s in _STATUS]
    status = _STATUS[chunk[statuses[-1]]]
    title_at = next(
        (i for i in range(statuses[0] + 1, len(chunk)) if chunk[i] not in _STATUS), None
    )
    if title_at is None:
        raise LayoutChanged(f"{where}: 도서명 글자가 없음")
    book = chunk[title_at]
    store = chunk[title_at + 1] if title_at + 1 < len(chunk) else ""
    if store in ("건", "각", "원") or _is_number(store) or store in _STATUS:
        store = ""

    after = chunk[title_at + 1 :]
    count = None
    won_after = -1
    if "건" in after and after.index("건") > 0 and _is_number(after[after.index("건") - 1]):
        won_after = after.index("건")
        count = textkit.parse_num(after[won_after - 1])
    pairs = [
        i
        for i in range(won_after + 1, len(after) - 1)
        if _is_number(after[i]) and after[i + 1] == "원"
    ]
    if not pairs:
        raise LayoutChanged(f"{where}: 총수익액 글자가 없음")
    price = None
    revenue_at = pairs[0]
    if "각" in after[won_after + 1 :]:
        if len(pairs) < 2:
            raise LayoutChanged(f"{where}: 단가 다음 총수익액이 없음")
        price = textkit.parse_num(after[pairs[0]])
        revenue_at = pairs[1]
    revenue = textkit.parse_num(after[revenue_at])
    if revenue is None:
        raise LayoutChanged(f"{where}: 총수익액이 숫자가 아님")

    ref = entry_date
    dims = {"entry": f"{entry_date.isoformat()}#{serial}", "book": book, "status": status}
    if store:
        dims["store"] = store
    out = [textkit.metric(bundle, "sales.bookk.revenue_krw", revenue, ref_date=ref, dims=dims)]
    if count is not None:
        out.append(textkit.metric(bundle, "sales.bookk.units", count, ref_date=ref, dims=dims))
    if price is not None:
        out.append(
            textkit.metric(bundle, "sales.bookk.unit_price_krw", price, ref_date=ref, dims=dims)
        )
    return out


def extract(bundle: RawBundle) -> list[Metric]:
    """bookk 원본 묶음에서 건별 수익 · 총액 · 건수를 뽑는다. 여러 쪽을 한 목록으로 잇는다.

    Args:
        bundle: deposit 쪽(텍스트 · snapshot)과 deposit_p2 … deposit_p5 중 ok 인 쪽이
            있는 하루 묶음.

    Returns:
        지표 목록.

    Raises:
        LayoutChanged: 총 수익액 · 헤드라인 건수가 없거나, 읽은 건 수가 헤드라인과 다를 때.
    """
    lines = textkit.lines(textkit.page_file(bundle, PAGE, "text"))
    total_line = next((s for s in lines if _TOTAL.fullmatch(s)), None)
    if total_line is None:
        raise LayoutChanged(f"{PAGE}: 「총 … 원」 줄 없음")
    total = textkit.parse_num(total_line)
    if total is None:
        raise LayoutChanged(f"{PAGE}: 총 수익액이 숫자가 아님")

    headline = next((m for s in lines if (m := _HEADLINE.fullmatch(s))), None)
    if headline is None:
        raise LayoutChanged(f"{PAGE}: 「저자 수익내역N건」 줄 없음")
    listed = textkit.parse_num(headline.group(1))
    if listed is None:
        raise LayoutChanged(f"{PAGE}: 헤드라인 건수가 숫자가 아님")
    entry_count = int(listed)

    # 최신순 목록을 쪽 순서대로 잇는다. 쪽이 없거나 ok 가 아니면 건너뛴다.
    leaves = _leaves(textkit.page_file(bundle, PAGE, "snapshot"))
    for page_id in EXTRA_PAGES:
        if _page_ok(bundle, page_id):
            leaves += _leaves(textkit.page_file(bundle, page_id, "snapshot"))

    chunks = _chunks(leaves)
    if len(chunks) < entry_count:
        raise LayoutChanged("수익 건 일부만 읽음 — 쪽을 더 열어야 함")
    if len(chunks) > entry_count:
        raise LayoutChanged(f"수익 건이 헤드라인({entry_count}건)보다 많이 읽힘")

    per_date: dict[str, int] = {}
    entries: list[Metric] = []
    for chunk, entry_date in zip(chunks, _assign_dates(bundle.obs_date, chunks), strict=True):
        key = entry_date.isoformat()
        per_date[key] = per_date.get(key, 0) + 1
        entries.extend(_entry(chunk, entry_date, per_date[key], bundle))

    return [
        textkit.metric(bundle, "sales.bookk.revenue_total", total),
        *entries,
        textkit.metric(bundle, "sales.bookk.entry_count", float(entry_count)),
    ]
