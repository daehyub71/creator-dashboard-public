// 직접 그리는 SVG 조각 (라이브러리 없음). 좌표 · 눈금 · 막대 높이 · 추세선 계산은 순수 함수로 둔다.
// 모든 라벨은 escapeHtml 을 거친 뒤에 SVG 문자열에 들어간다.

import { escapeHtml, fmtInt, fmtShortDate } from "./format.js";

const round1 = (x) => Math.round(x * 10) / 10;
const roundTo = (x) => Math.round(x * 1e6) / 1e6;

/**
 * 눈금 간격을 1·2·2.5·5·10 × 10^k 중에서 고른다.
 * @param {number} rawStep 이상적인 간격
 * @returns {number} 보기 좋은 간격
 */
export function niceStep(rawStep) {
  if (!(rawStep > 0)) return 1;
  const base = 10 ** Math.floor(Math.log10(rawStep));
  const f = rawStep / base;
  let nice = 10;
  if (f <= 1) nice = 1;
  else if (f <= 2) nice = 2;
  else if (f <= 2.5) nice = 2.5;
  else if (f <= 5) nice = 5;
  return nice * base;
}

/**
 * 0 에서 최댓값을 넘는 눈금 목록.
 * @param {number} max 값의 최댓값
 * @param {number} [count=4] 대략의 눈금 칸 수
 * @returns {number[]} 오름차순 눈금 (맨 끝이 최댓값 이상)
 */
export function niceTicks(max, count = 4) {
  if (!(max > 0)) return [0, 1];
  const step = niceStep(max / count);
  const n = Math.ceil(max / step);
  return Array.from({ length: n + 1 }, (_, i) => roundTo(i * step));
}

/**
 * 값 목록을 가로 칸에 맞춰 점 좌표로 바꾼다 (칸 하나가 한 점).
 * @param {number[]} values 값 목록
 * @param {{x0: number, x1: number, y0: number, y1: number}} box 그림 영역 (y0 위, y1 아래)
 * @param {number} domainMax 세로 눈금 최댓값
 * @returns {{x: number, y: number}[]} 점 좌표
 */
export function linePoints(values, box, domainMax) {
  const n = values.length;
  const span = domainMax > 0 ? domainMax : 1;
  return values.map((v, i) => {
    const x = n === 1 ? (box.x0 + box.x1) / 2 : box.x0 + (i * (box.x1 - box.x0)) / (n - 1);
    const y = box.y1 - (v / span) * (box.y1 - box.y0);
    return { x, y };
  });
}

/**
 * 점 목록을 SVG path d 문자열로 (M · L).
 * @param {{x: number, y: number}[]} points 점 좌표
 * @returns {string} 예: "M0 100 L50 50"
 */
export function pathD(points) {
  return points
    .map((p, i) => `${i === 0 ? "M" : "L"}${round1(p.x)} ${round1(p.y)}`)
    .join(" ");
}

/**
 * 막대 높이 (0 이상, 최댓값에 맞춰 비례).
 * @param {number[]} values 값 목록
 * @param {number} maxHeight 최댓값에 해당하는 높이
 * @param {number} [domainMax] 세로 눈금 최댓값 (없으면 값의 최댓값)
 * @returns {number[]} 막대 높이
 */
export function barHeights(values, maxHeight, domainMax) {
  const top = domainMax ?? values.reduce((m, v) => Math.max(m, v), 0);
  return values.map((v) => {
    if (!(top > 0) || !(v > 0)) return 0;
    return (v / top) * maxHeight;
  });
}

/**
 * 막대 사각형 목록 (가로 칸의 60%를 막대로 쓴다).
 * @param {number[]} values 값 목록
 * @param {{x0: number, x1: number, y0: number, y1: number}} box 그림 영역
 * @param {number} domainMax 세로 눈금 최댓값
 * @returns {{x: number, y: number, w: number, h: number}[]} 막대 좌표
 */
export function barRects(values, box, domainMax) {
  const n = values.length;
  if (!n) return [];
  const slot = (box.x1 - box.x0) / n;
  const w = slot * 0.6;
  const heights = barHeights(values, box.y1 - box.y0, domainMax);
  return heights.map((h, i) => ({
    x: box.x0 + i * slot + (slot - w) / 2,
    y: box.y1 - h,
    w,
    h,
  }));
}

/**
 * 추세선(표 줄 끝 120×28)의 points 문자열.
 * @param {number[]} values 값 목록
 * @param {{width?: number, height?: number, pad?: number}} [opts] 크기
 * @returns {string} 예: "2,26 60,14 118,2" (값이 없으면 빈 문자열)
 */
export function sparkPoints(values, { width = 120, height = 28, pad = 2 } = {}) {
  const n = values.length;
  if (!n) return "";
  const min = values.reduce((m, v) => Math.min(m, v), Infinity);
  const max = values.reduce((m, v) => Math.max(m, v), -Infinity);
  const span = max - min || 1;
  return values
    .map((v, i) => {
      const x = n === 1 ? width / 2 : pad + (i * (width - 2 * pad)) / (n - 1);
      const y = pad + (1 - (v - min) / span) * (height - 2 * pad);
      return `${round1(x)},${round1(y)}`;
    })
    .join(" ");
}

/**
 * 이번 · 직전 기간 추이의 요약 문장 (aria-label 용).
 * @param {{label: string, unit: string, current: [string, number][], previous: [string, number][]}} trend 정규화된 추이
 * @returns {string} 예: "조회수 추이, 이번 기간 30일 합계 48,210회, 직전 기간 합계 42,000회"
 */
export function trendSummary(trend) {
  const unit = trend.unit ?? "";
  const sum = (arr) => arr.reduce((a, p) => a + p[1], 0);
  let text = `${trend.label} 추이, 이번 기간 ${trend.current.length}일 합계 ${fmtInt(sum(trend.current))}${unit}`;
  if (trend.previous.length) {
    text += `, 직전 기간 합계 ${fmtInt(sum(trend.previous))}${unit}`;
  }
  return text;
}

const MIN_CHART_WIDTH = 280;
const DEFAULT_CHART_WIDTH = 640;

/**
 * 차트 폭을 정한다. 화면 폭에 맞춰 넘기되 최소 280 으로 막는다 (글자가 너무 작아지지 않게).
 * @param {number | undefined} width 요청 폭 (픽셀)
 * @returns {number} 실제 폭
 */
function chartWidth(width) {
  if (!Number.isFinite(width)) return DEFAULT_CHART_WIDTH;
  return Math.max(MIN_CHART_WIDTH, Math.round(width));
}

function svgWrap(width, height, label, inner) {
  return `<svg class="chart" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}" role="img" aria-label="${escapeHtml(label)}">${inner}</svg>`;
}

function maxOf(values) {
  return values.reduce((m, v) => Math.max(m, v), 0);
}

// 세로축 눈금 글자의 왼쪽 여백 계산. 축 글자는 CSS `.axis` 11px 이고, 숫자 · 쉼표 한 글자 폭을 넉넉히 7px 로 본다.
const AXIS_CHAR_W = 7;
const AXIS_LABEL_GAP = 8; // 눈금 글자와 그림 영역 사이 간격
const AXIS_PAD = 4; // 가장 긴 글자가 SVG 왼쪽 가장자리에 붙지 않도록 여유
const MIN_LEFT_MARGIN = 48; // 짧은 눈금(예: 300)일 때의 기존 여백 — 이보다 줄지 않는다

/**
 * 눈금 글자 중 가장 긴 것에 맞춘 왼쪽 여백 (최소 48).
 * @param {number[]} ticks 눈금 값 목록
 * @returns {number} 그림 영역 왼쪽 x (픽셀)
 */
function leftMarginFor(ticks) {
  const longest = ticks.reduce((m, t) => Math.max(m, fmtInt(t).length), 0);
  return Math.max(MIN_LEFT_MARGIN, Math.ceil(longest * AXIS_CHAR_W) + AXIS_LABEL_GAP + AXIS_PAD);
}

/**
 * 마우스 x 에 가장 가까운 점의 index. 점이 없으면 null.
 * @param {number[]} xs 점의 x 좌표 (그림 좌표)
 * @param {number} x 마우스 x (그림 좌표)
 * @returns {number | null} index
 */
export function nearestIndex(xs, x) {
  if (!xs.length) return null;
  let best = 0;
  let bestDist = Infinity;
  xs.forEach((v, i) => {
    const d = Math.abs(v - x);
    if (d < bestDist) {
      bestDist = d;
      best = i;
    }
  });
  return best;
}

/**
 * 키보드 화살표로 점을 옮긴다. 처음(null)이면 오른쪽은 첫 점, 왼쪽은 마지막 점.
 * @param {number | null} current 지금 점 index
 * @param {number} delta 1(오른쪽) 또는 -1(왼쪽)
 * @param {number} count 점 개수
 * @returns {number | null} 새 index (점이 없으면 null)
 */
export function stepIndex(current, delta, count) {
  if (count <= 0) return null;
  if (current === null || current === undefined) return delta > 0 ? 0 : count - 1;
  return Math.min(count - 1, Math.max(0, current + delta));
}

/**
 * 값 상자의 왼쪽 위치. 점 오른쪽에 두고, 넘치면 왼쪽에 둔다. 차트 칸 밖으로 나가지 않게 자른다.
 * @param {number} x 점의 x (칸 기준 픽셀)
 * @param {number} boxW 상자 폭
 * @param {number} slotW 차트 칸 폭
 * @returns {number} 상자 왼쪽 (0 이상)
 */
export function hoverBoxLeft(x, boxW, slotW) {
  const gap = 12;
  let left = x + gap;
  if (left + boxW > slotW) left = x - gap - boxW;
  return Math.max(0, Math.min(left, Math.max(0, slotW - boxW)));
}

/**
 * 선 추이 SVG 와 마우스 올림용 정보. 이번 기간은 실선 · 면, 직전 기간은 회색 점선.
 * @param {{label: string, unit: string, current: [string, number][], previous: [string, number][]}} trend 정규화된 추이
 * @param {{width?: number}} [opts] 그림 폭 (픽셀, 최소 280, 기본 640). 높이는 220 고정.
 * @returns {{svg: string, W: number, xs: number[], lines: (i: number) => string[]}} SVG 문자열 · 점 x · index 별 상자 글
 */
export function trendChart(trend, { width } = {}) {
  const W = chartWidth(width);
  const H = 220;
  const cur = trend.current;
  const prev = trend.previous;
  const ticks = niceTicks(maxOf([...cur, ...prev].map((p) => p[1])));
  const box = { x0: leftMarginFor(ticks), x1: W - 12, y0: 12, y1: H - 28 };
  const top = ticks[ticks.length - 1];
  const unit = trend.unit ?? "";
  const label = escapeHtml(trend.label);

  const grid = ticks
    .map((t) => {
      const y = box.y1 - (t / top) * (box.y1 - box.y0);
      return `<line class="grid-line" x1="${box.x0}" x2="${box.x1}" y1="${round1(y)}" y2="${round1(y)}"/><text class="axis" x="${box.x0 - AXIS_LABEL_GAP}" y="${round1(y + 4)}" text-anchor="end">${fmtInt(t)}</text>`;
    })
    .join("");

  const prevPts = linePoints(prev.map((p) => p[1]), box, top);
  const prevPath = prevPts.length ? `<path class="series-prev" d="${pathD(prevPts)}"/>` : "";

  const curPts = linePoints(cur.map((p) => p[1]), box, top);
  let area = "";
  if (curPts.length) {
    const base = box.y1;
    const first = curPts[0];
    const last = curPts[curPts.length - 1];
    area = `<path class="series-area" d="${pathD(curPts)} L${round1(last.x)} ${base} L${round1(first.x)} ${base} Z"/>`;
  }
  const curPath = curPts.length ? `<path class="series-cur" d="${pathD(curPts)}"/>` : "";
  const dots = curPts
    .map((p, i) => {
      const [date, value] = cur[i];
      const title = escapeHtml(`${trend.label} ${fmtShortDate(date)} ${fmtInt(value)}${unit}`);
      return `<circle class="pt" cx="${round1(p.x)}" cy="${round1(p.y)}" r="2.5"><title>${title}</title></circle>`;
    })
    .join("");

  let xLabels = "";
  if (cur.length) {
    xLabels =
      `<text class="axis" x="${box.x0}" y="${H - 8}" text-anchor="start">${escapeHtml(fmtShortDate(cur[0][0]))}</text>` +
      `<text class="axis" x="${box.x1}" y="${H - 8}" text-anchor="end">${escapeHtml(fmtShortDate(cur[cur.length - 1][0]))}</text>`;
  }

  const summary = trendSummary(trend);
  const svg = svgWrap(W, H, summary, `${grid}${area}${prevPath}${curPath}${dots}${xLabels}`);
  const lines = (i) => {
    const out = [String(cur[i][0]), `이번 기간 ${fmtInt(cur[i][1])}${unit}`];
    if (i < prev.length) out.push(`직전 기간 ${fmtInt(prev[i][1])}${unit}`);
    return out;
  };
  return { svg, W, xs: curPts.map((p) => p.x), lines };
}

/**
 * 선 추이 SVG 문자열 (trendChart 의 svg).
 * @param {{label: string, unit: string, current: [string, number][], previous: [string, number][]}} trend 정규화된 추이
 * @param {{width?: number}} [opts] 그림 폭
 * @returns {string} SVG 문자열
 */
export function trendSvg(trend, opts = {}) {
  return trendChart(trend, opts).svg;
}

/**
 * 막대 추이 SVG 와 마우스 올림용 정보 (월 수입 등). 최근 막대만 진하게, 값은 최근 막대 위에 표시한다.
 * 응답의 missing({기간: 이름}) 이 있으면 그 막대의 상자에 「값 없음: 이름」(정산 전이거나 그 달 자료가 없음) 한 줄을 더한다.
 * @param {{label: string, unit: string, current: [string, number][], missing?: Record<string, string>}} trend 정규화된 추이
 * @param {{width?: number}} [opts] 그림 폭 (픽셀, 최소 280, 기본 640). 높이는 200 고정.
 * @returns {{svg: string, W: number, xs: number[], lines: (i: number) => string[]}} SVG · 막대 중심 x · index 별 상자 글
 */
export function barChart(trend, { width } = {}) {
  const W = chartWidth(width);
  const H = 200;
  const values = trend.current.map((p) => p[1]);
  const ticks = niceTicks(maxOf(values));
  const box = { x0: leftMarginFor(ticks), x1: W - 12, y0: 24, y1: H - 28 };
  const top = ticks[ticks.length - 1];
  const unit = trend.unit ?? "";
  const rects = barRects(values, box, top);
  const n = values.length;
  const showAllLabels = n <= 12;

  const bars = rects
    .map((r, i) => {
      const latest = i === n - 1;
      const [name, value] = trend.current[i];
      const title = escapeHtml(`${trend.label} ${name} ${fmtInt(value)}${unit}`);
      const rad = Math.min(4, r.w / 2, r.h);
      const d =
        r.h <= 0
          ? ""
          : `M${round1(r.x)} ${round1(r.y + rad)} Q${round1(r.x)} ${round1(r.y)} ${round1(r.x + rad)} ${round1(r.y)} ` +
            `L${round1(r.x + r.w - rad)} ${round1(r.y)} Q${round1(r.x + r.w)} ${round1(r.y)} ${round1(r.x + r.w)} ${round1(r.y + rad)} ` +
            `L${round1(r.x + r.w)} ${round1(box.y1)} L${round1(r.x)} ${round1(box.y1)} Z`;
      const cls = latest ? "bar bar-latest" : "bar";
      const valueText = latest
        ? `<text class="bar-value" x="${round1(r.x + r.w / 2)}" y="${round1(r.y - 6)}" text-anchor="middle">${escapeHtml(fmtInt(value) + unit)}</text>`
        : "";
      const catX = round1(r.x + r.w / 2);
      const showLabel = showAllLabels || i === 0 || i === n - 1;
      const catText = showLabel
        ? `<text class="axis" x="${catX}" y="${H - 8}" text-anchor="middle">${escapeHtml(name)}</text>`
        : "";
      return `<path class="${cls}" d="${d}"><title>${title}</title></path>${valueText}${catText}`;
    })
    .join("");

  const grid = ticks
    .map((t) => {
      const y = box.y1 - (t / top) * (box.y1 - box.y0);
      return `<line class="grid-line" x1="${box.x0}" x2="${box.x1}" y1="${round1(y)}" y2="${round1(y)}"/><text class="axis" x="${box.x0 - AXIS_LABEL_GAP}" y="${round1(y + 4)}" text-anchor="end">${fmtInt(t)}</text>`;
    })
    .join("");

  const summary = `${trend.label} 막대 ${n}개, 합계 ${fmtInt(values.reduce((a, v) => a + v, 0))}${unit}`;
  const svg = svgWrap(W, H, summary, `${grid}${bars}`);
  const missing = trend.missing ?? {};
  const lines = (i) => {
    const [name, value] = trend.current[i];
    const out = [`${name} · ${fmtInt(value)}${unit}`];
    if (missing[name]) out.push(`값 없음: ${missing[name]}`);
    return out;
  };
  return { svg, W, xs: rects.map((r) => r.x + r.w / 2), lines };
}

/**
 * 막대 추이 SVG 문자열 (barChart 의 svg).
 * @param {{label: string, unit: string, current: [string, number][]}} trend 정규화된 추이
 * @param {{width?: number}} [opts] 그림 폭
 * @returns {string} SVG 문자열
 */
export function barSvg(trend, opts = {}) {
  return barChart(trend, opts).svg;
}

/**
 * 표 줄 끝 추세선 120×28.
 * @param {number[]} values 값 목록
 * @param {string} label 행 · 열 이름 (aria-label 용)
 * @returns {string} SVG 문자열 (값이 없으면 빈 문자열)
 */
export function sparkSvg(values, label) {
  const points = sparkPoints(values);
  if (!points) return "";
  const text = escapeHtml(`${label} 추세 ${values.length}개 값`);
  return `<svg class="spark" width="120" height="28" viewBox="0 0 120 28" role="img" aria-label="${text}"><polyline points="${points}"/></svg>`;
}

const ICON_PATHS = {
  check: '<path d="M3 8.5l3 3 7-7"/>',
  alert: '<path d="M8 3v6"/><path d="M8 12.2v.8"/>',
  lock: '<rect x="3.5" y="7" width="9" height="7" rx="1"/><path d="M5.5 7V5a2.5 2.5 0 0 1 5 0v2"/>',
  clock: '<circle cx="8" cy="8" r="5.5"/><path d="M8 5v3l2 1.5"/>',
  power: '<path d="M8 2.5v5"/><path d="M5 4.2a5 5 0 1 0 6 0"/>',
  x: '<path d="M4 4l8 8M12 4l-8 8"/>',
  question: '<path d="M6.3 6.2a1.8 1.8 0 1 1 2.4 1.7c-.4.2-.7.6-.7 1v.6"/><path d="M8 12.2v.8"/>',
};

/**
 * 상태 아이콘 (직접 그린 선 SVG, 색은 currentColor).
 * @param {string} key check · alert · lock · clock · power · x · question 중 하나 (모르면 question)
 * @returns {string} SVG 문자열
 */
export function iconSvg(key) {
  const paths = Object.prototype.hasOwnProperty.call(ICON_PATHS, key) ? ICON_PATHS[key] : ICON_PATHS.question;
  return `<svg class="icon" viewBox="0 0 16 16" aria-hidden="true" focusable="false" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">${paths}</svg>`;
}
