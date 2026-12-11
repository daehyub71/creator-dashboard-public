"""jakkawa 추출기 — 월별 판매 · 정산 표, 판매 · 대여 건수 표, 누적 합계.

읽는 구조
- 표 : snapshot(접근성 트리). 표 제목 heading(「월별 판매액 및 정산액」「월별 판매 및 대여 건수」)
  다음부터 다음 heading 전까지의 row 들을 쓴다. 표 한 개는 다음 row 로 이루어진다.
  · 머리글 row — 칸이 모두 columnheader (판매 표: 도서명 · 정산액 · 판매액합계 · 서점들…)
  · 월 row — 칸 1개(gridcell, YYMM 「2605」). 책 row 와 같은 순서로 짝짓는다(i번째끼리 같은 달).
  · 책 row — 칸이 머리글과 같은 수. 빈 서점 칸도 빈 gridcell 로 남아 있어 칸 위치를 지킨다.
- 누적 합계 : 텍스트 파일. 「누적 정산액」 · 「누적 기부액」 라벨 다음 줄의 값(없으면 건너뜀).

왜 텍스트 파일이 아니라 snapshot 으로 표를 읽나: 텍스트는 값을 라벨과 떨어뜨려 몰아 내보내
책 · 서점 · 달의 짝을 잃는다. snapshot 은 칸 단위라 빈 칸까지 위치가 보인다.

지표
- sales.jakkawa.settlement_krw · sales_krw · store_sales_krw — ref_date=YYYY-MM, dims book(·store)
- sales.jakkawa.units — 건수 표의 서점별 칸(총합계 칸은 쓰지 않는다), ref_date=YYYY-MM
- sales.jakkawa.cumulative_krw · donation_krw — ref_date=모은 날

필수 : 판매 표 제목과 머리글 구조, 그리고 정산액 또는 판매액이 있는 달이 하나 이상.
그렇지 않으면 LayoutChanged. 빈 칸은 0 으로 채우지 않고 건너뛴다.

과거 채우기 쪽(`monthly_<표번호>_<연도>`, 표 1 = 판매액 · 정산액, 표 2 = 판매 · 대여 건수)은
스냅샷에서 그 표만 읽는다. 행이 없는 연도는 오류가 아니다. 같은 달 · 지표는 평소 쪽이 이긴다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from collector import textkit
from collector.types import LayoutChanged, Metric, RawBundle

PAGE = "monthly"
SALES_TITLE = "월별 판매액 및 정산액"
COUNT_TITLE = "월별 판매 및 대여 건수"
_MONTH = re.compile(r"^(\d{2})(\d{2})$")
_BACKFILL_PREFIX = "monthly_"
_BACKFILL_ID = re.compile(r"^monthly_(\d)_(\d{4})$")
_BLANK = ("", "-", "—")


@dataclass
class _Node:
    """snapshot 한 줄 — 역할 · 글자 · 자식."""

    role: str
    value: str | None
    children: list[_Node] = field(default_factory=list)

    def text(self) -> str:
        """이 노드 아래 글자를 이어 붙인다(빈 칸이면 빈 문자열)."""
        if self.role == "text":
            return (self.value or "").strip()
        return "".join(child.text() for child in self.children).strip()


def _parse_snapshot(source: str) -> list[_Node]:
    """들여쓰기로 이어진 snapshot 을 트리로 만들고, 문서 순서(앞에서부터)의 노드 목록을 낸다."""
    root = _Node(role="root", value=None)
    stack: list[tuple[int, _Node]] = [(-1, root)]
    for raw in source.splitlines():
        body = raw.strip()
        if not body or body.startswith("["):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        match = re.match(r'text "(.*)"$', body)
        node = (
            _Node(role="text", value=match.group(1))
            if match
            else _Node(role=body.split()[0], value=None)
        )
        while stack[-1][0] >= indent:
            stack.pop()
        stack[-1][1].children.append(node)
        stack.append((indent, node))
    ordered: list[_Node] = []
    pending = [root]
    while pending:
        node = pending.pop()
        if node is not root:
            ordered.append(node)
        pending.extend(reversed(node.children))
    return ordered


@dataclass(frozen=True)
class _Table:
    """읽은 표 한 개 — 머리글 · 달(YYYY-MM) 목록 · 책별 칸 글자."""

    header: tuple[str, ...]
    months: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]


def _read_table(
    nodes: list[_Node], title: str, where: str, *, allow_empty: bool = False
) -> _Table | None:
    """제목 heading 뒤부터 다음 heading 전까지의 row 로 표를 읽는다. 제목이 없으면 None.

    allow_empty 면 머리글만 있고 책 줄이 없는 표도 빈 표로 돌려준다(과거 채우기 연도).
    """
    start = next(
        (i for i, n in enumerate(nodes) if n.role == "heading" and title in n.text()), None
    )
    if start is None:
        return None
    header: list[str] | None = None
    months: list[str] = []
    rows: list[tuple[str, ...]] = []
    for node in nodes[start + 1 :]:
        if node.role == "heading":
            break
        if node.role != "row":
            continue
        cells = [c for c in node.children if c.role in ("gridcell", "columnheader")]
        if cells and all(c.role == "columnheader" for c in cells):
            if len(cells) > 1:
                header = [c.text() for c in cells]
        elif len(cells) == 1:
            months.append(cells[0].text())
        elif cells:
            rows.append(tuple(c.text() for c in cells))
    if header is None or header[0] != "도서명":
        raise LayoutChanged(f"{where}: 머리글 구조가 다름")
    if len(months) != len(rows) or (not rows and not allow_empty):
        raise LayoutChanged(f"{where}: 월 줄과 책 줄 수가 맞지 않음")
    if any(len(row) != len(header) for row in rows):
        raise LayoutChanged(f"{where}: 책 줄 칸 수가 머리글과 다름")
    return _Table(
        header=tuple(header),
        months=tuple(_month_iso(m, where) for m in months),
        rows=tuple(rows),
    )


def _month_iso(code: str, where: str) -> str:
    """「2605」 → 「2026-05」. 모양이 다르면 LayoutChanged."""
    m = _MONTH.fullmatch(code)
    if m is None or not 1 <= int(m.group(2)) <= 12:
        raise LayoutChanged(f"{where}: 월 표기가 YYMM 이 아님")
    return f"20{m.group(1)}-{m.group(2)}"


def _cell_num(text: str, where: str) -> float | None:
    """칸 글자를 숫자로. 빈 칸(또는 대시)은 None, 숫자가 아니면 LayoutChanged."""
    if text in _BLANK:
        return None
    value = textkit.parse_num(text)
    if value is None:
        raise LayoutChanged(f"{where}: 칸 값이 숫자가 아님")
    return value


def _sales_metrics(bundle: RawBundle, table: _Table) -> list[Metric]:
    """판매 표 → 책별 정산액 · 판매액 · 서점별 판매액."""
    where = f"{PAGE} 판매 표"
    if table.header[1:3] != ("정산액", "판매액합계"):
        raise LayoutChanged(f"{where}: 정산액 · 판매액합계 머리글 없음")
    stores = table.header[3:]
    out: list[Metric] = []
    for ref, cells in zip(table.months, table.rows, strict=True):
        book = cells[0]
        if not book:
            raise LayoutChanged(f"{where}: 도서명 빈 줄")
        settlement = _cell_num(cells[1], where)
        sales = _cell_num(cells[2], where)
        dims = {"book": book}
        if settlement is not None:
            out.append(
                textkit.metric(
                    bundle, "sales.jakkawa.settlement_krw", settlement, ref_date=ref, dims=dims
                )
            )
        if sales is not None:
            out.append(
                textkit.metric(bundle, "sales.jakkawa.sales_krw", sales, ref_date=ref, dims=dims)
            )
        for store, cell in zip(stores, cells[3:], strict=True):
            value = _cell_num(cell, where)
            if value is not None:
                out.append(
                    textkit.metric(
                        bundle,
                        "sales.jakkawa.store_sales_krw",
                        value,
                        ref_date=ref,
                        dims={"book": book, "store": store},
                    )
                )
    if table.rows and not any(m.key != "sales.jakkawa.store_sales_krw" for m in out):
        raise LayoutChanged(f"{where}: 정산액 · 판매액이 있는 달이 없음")
    return out


def _units_metrics(bundle: RawBundle, table: _Table) -> list[Metric]:
    """건수 표 → 책별 서점별 판매 · 대여 건수(총합계 칸은 쓰지 않는다)."""
    where = f"{PAGE} 건수 표"
    if table.header[1] != "총합계":
        raise LayoutChanged(f"{where}: 총합계 머리글 없음")
    stores = table.header[2:]
    out: list[Metric] = []
    for ref, cells in zip(table.months, table.rows, strict=True):
        book = cells[0]
        for store, cell in zip(stores, cells[2:], strict=True):
            value = _cell_num(cell, where)
            if value is not None:
                out.append(
                    textkit.metric(
                        bundle,
                        "sales.jakkawa.units",
                        value,
                        ref_date=ref,
                        dims={"book": book, "store": store},
                    )
                )
    return out


def _shown_total(lines: list[str], label: str, key: str, bundle: RawBundle) -> Metric | None:
    """라벨 다음 줄 값을 지표로. 라벨이나 값이 없으면 None(선택 값)."""
    try:
        value = textkit.num_after(lines, label, where=f"{PAGE} 합계")
    except LayoutChanged:
        return None
    return textkit.metric(bundle, key, value)


def extract(bundle: RawBundle) -> list[Metric]:
    """jakkawa 원본 묶음에서 지표를 뽑는다.

    Args:
        bundle: monthly 쪽의 text · snapshot 파일이 있는 하루 묶음.

    Returns:
        지표 목록.

    Raises:
        LayoutChanged: 판매 표 구조가 없거나 필수 값이 없을 때.
    """
    nodes = _parse_snapshot(textkit.page_file(bundle, PAGE, "snapshot"))
    sales = _read_table(nodes, SALES_TITLE, f"{PAGE} 판매 표")
    if sales is None:
        raise LayoutChanged(f"{PAGE}: 「{SALES_TITLE}」 표 없음")
    out = _sales_metrics(bundle, sales)
    counts = _read_table(nodes, COUNT_TITLE, f"{PAGE} 건수 표")
    if counts is not None:
        out.extend(_units_metrics(bundle, counts))

    lines = textkit.lines(textkit.page_file(bundle, PAGE, "text"))
    for label, key in (
        ("누적 정산액", "sales.jakkawa.cumulative_krw"),
        ("누적 기부액", "sales.jakkawa.donation_krw"),
    ):
        total = _shown_total(lines, label, key, bundle)
        if total is not None:
            out.append(total)
    return textkit.merge_backfill(out, _backfill_metrics(bundle))


def _backfill_metrics(bundle: RawBundle) -> list[Metric]:
    """과거 채우기 연도 스냅샷에서 지표를 뽑는다. 표 번호 1 · 2 만 쓰고, 나머지는 무시한다."""
    out: list[Metric] = []
    for page_id, source in textkit.backfill_files(bundle, _BACKFILL_PREFIX, "snapshot"):
        match = _BACKFILL_ID.match(page_id)
        if match is None:
            continue
        number = match.group(1)
        nodes = _parse_snapshot(source)
        if number == "1":
            table = _read_table(nodes, SALES_TITLE, f"{page_id} 판매 표", allow_empty=True)
            # 판매가 없던 해의 빈 표는 옛 양식(「기부금액」 열)일 수 있어 건너뛴다(12-10 실데이터)
            if table is not None and table.rows:
                out.extend(_sales_metrics(bundle, table))
        elif number == "2":
            table = _read_table(nodes, COUNT_TITLE, f"{page_id} 건수 표", allow_empty=True)
            if table is not None and table.rows:
                out.extend(_units_metrics(bundle, table))
    return out
