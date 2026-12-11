// server/static/charts.js 순수 함수 테스트 (좌표 · 눈금 · 막대 · 추세선 · SVG 조각, node --test).
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  niceStep,
  niceTicks,
  linePoints,
  pathD,
  barHeights,
  barRects,
  sparkPoints,
  trendSummary,
  trendSvg,
  barSvg,
  sparkSvg,
  iconSvg,
  nearestIndex,
  stepIndex,
  hoverBoxLeft,
  trendChart,
  barChart,
} from "../../server/static/charts.js";

test("charts_niceStep_picks_round_steps", () => {
  assert.equal(niceStep(12052), 20000);
  assert.equal(niceStep(1.75), 2);
  assert.equal(niceStep(0), 1);
});

test("charts_niceTicks_start_at_zero_and_cover_max", () => {
  assert.deepEqual(niceTicks(48210), [0, 20000, 40000, 60000]);
  const t = niceTicks(7);
  assert.equal(t[0], 0);
  assert.ok(t[t.length - 1] >= 7);
  assert.deepEqual(niceTicks(0), [0, 1]);
});

test("charts_linePoints_maps_values_to_box", () => {
  const box = { x0: 0, x1: 100, y0: 0, y1: 100 };
  assert.deepEqual(linePoints([0, 50, 100], box, 100), [
    { x: 0, y: 100 },
    { x: 50, y: 50 },
    { x: 100, y: 0 },
  ]);
  assert.deepEqual(linePoints([5], box, 10), [{ x: 50, y: 50 }]);
});

test("charts_pathD_builds_move_and_line", () => {
  assert.equal(pathD([{ x: 0, y: 100 }, { x: 50, y: 50.25 }]), "M0 100 L50 50.3");
  assert.equal(pathD([]), "");
});

test("charts_barHeights_scale_to_max_and_clamp_non_positive", () => {
  assert.deepEqual(barHeights([0, 5, 10], 100), [0, 50, 100]);
  assert.deepEqual(barHeights([0, 0, 0], 100), [0, 0, 0]);
  assert.deepEqual(barHeights([-3, 10], 100, 20), [0, 50]);
});

test("charts_barRects_keep_bars_inside_box", () => {
  const rects = barRects([10, 0], { x0: 0, x1: 100, y0: 0, y1: 100 }, 10);
  assert.equal(rects.length, 2);
  assert.equal(rects[0].h, 100);
  assert.equal(rects[0].y, 0);
  assert.equal(rects[1].h, 0);
  assert.ok(rects[0].x >= 0 && rects[0].x + rects[0].w <= 50);
});

test("charts_sparkPoints_fits_120x28", () => {
  assert.equal(sparkPoints([1, 2, 3]), "2,26 60,14 118,2");
  assert.equal(sparkPoints([]), "");
});

test("charts_trendSummary_mentions_both_periods_when_present", () => {
  const text = trendSummary({
    label: "조회수",
    unit: "회",
    current: [["2026-11-10", 1350], ["2026-11-11", 1420]],
    previous: [["2026-10-11", 1300]],
  });
  assert.equal(text, "조회수 추이, 이번 기간 2일 합계 2,770회, 직전 기간 합계 1,300회");
});

test("charts_trendSvg_has_role_img_and_dashed_previous_series", () => {
  const svg = trendSvg({
    label: "조회수",
    unit: "회",
    current: [["2026-11-10", 1350], ["2026-11-11", 1420]],
    previous: [["2026-10-11", 1300], ["2026-10-12", 1260]],
  });
  assert.match(svg, /^<svg /);
  assert.match(svg, /role="img"/);
  assert.match(svg, /aria-label="조회수 추이/);
  assert.match(svg, /class="series-prev"/);
  assert.match(svg, /class="series-cur"/);
  assert.match(svg, /<title>조회수 11-10 1,350회<\/title>/);
});

test("charts_trendSvg_without_previous_has_no_dashed_path", () => {
  const svg = trendSvg({ label: "조회수", unit: "", current: [["2026-11-10", 1]], previous: [] });
  assert.doesNotMatch(svg, /series-prev/);
});

test("charts_svg_escapes_hostile_label", () => {
  const evil = `<img src=x onerror=alert(1)>`;
  const line = trendSvg({ label: evil, unit: "", current: [["2026-11-10", 1]], previous: [] });
  const bars = barSvg({ label: evil, unit: "", kind: "bars", current: [["2026-11", 3]], previous: [] });
  const spark = sparkSvg([1, 2], evil);
  for (const svg of [line, bars, spark]) {
    assert.doesNotMatch(svg, /<img/);
    assert.match(svg, /&lt;img/);
  }
});

test("charts_barSvg_marks_only_latest_bar_and_shows_its_value", () => {
  const svg = barSvg({
    label: "월 수입",
    unit: "원",
    current: [["2026-07", 100], ["2026-08", 300], ["2026-09", 200]],
    previous: [],
  });
  assert.equal((svg.match(/class="bar bar-latest"/g) ?? []).length, 1);
  assert.equal((svg.match(/class="bar"/g) ?? []).length, 2);
  assert.match(svg, /class="bar-value"[^>]*>200원</);
  assert.match(svg, /role="img"/);
});

test("charts_sparkSvg_empty_returns_blank_and_values_draw_polyline", () => {
  assert.equal(sparkSvg([], "x"), "");
  const svg = sparkSvg([120, 340], "영상 A 조회수");
  assert.match(svg, /<polyline points="/);
  assert.match(svg, /aria-label="영상 A 조회수 추세 2개 값"/);
});

test("charts_iconSvg_unknown_key_falls_back_to_question", () => {
  assert.equal(iconSvg("nope"), iconSvg("question"));
  assert.match(iconSvg("lock"), /aria-hidden="true"/);
});

test("charts_trendSvg_width_option_sets_viewbox_and_pixel_size", () => {
  const trend = { label: "조회수", unit: "", current: [["2026-11-10", 1], ["2026-11-11", 2]], previous: [] };
  const svg = trendSvg(trend, { width: 400 });
  assert.match(svg, /viewBox="0 0 400 220"/);
  assert.match(svg, /width="400" height="220"/);
  assert.match(trendSvg(trend), /viewBox="0 0 640 220"/, "기본 폭은 640");
});

test("charts_barSvg_width_option_clamps_to_minimum_280", () => {
  const trend = { label: "월 수입", unit: "", kind: "bars", current: [["2026-07", 1]], previous: [] };
  assert.match(barSvg(trend, { width: 500 }), /viewBox="0 0 500 200"/);
  assert.match(barSvg(trend, { width: 100 }), /width="280" height="200"/);
});

test("charts_nearestIndex_picks_closest_x", () => {
  assert.equal(nearestIndex([10, 50, 90], 58), 1);
  assert.equal(nearestIndex([10, 50, 90], -100), 0);
  assert.equal(nearestIndex([10, 50, 90], 1000), 2);
  assert.equal(nearestIndex([], 5), null);
});

test("charts_stepIndex_moves_and_clamps", () => {
  assert.equal(stepIndex(null, 1, 3), 0);
  assert.equal(stepIndex(null, -1, 3), 2);
  assert.equal(stepIndex(0, -1, 3), 0);
  assert.equal(stepIndex(1, 1, 3), 2);
  assert.equal(stepIndex(2, 1, 3), 2);
  assert.equal(stepIndex(0, 1, 0), null);
});

test("charts_hoverBoxLeft_stays_inside_slot", () => {
  assert.equal(hoverBoxLeft(10, 100, 400), 22);
  assert.equal(hoverBoxLeft(390, 100, 400), 278);
  assert.equal(hoverBoxLeft(20, 500, 400), 0);
});

test("charts_trendChart_hover_lines_show_date_current_and_previous", () => {
  const trend = {
    label: "조회수",
    unit: "회",
    kind: "line",
    current: [["2026-12-01", 100], ["2026-12-02", 200]],
    previous: [["2026-11-01", 90]],
  };
  const c = trendChart(trend, { width: 640 });
  assert.equal(c.W, 640);
  assert.equal(c.xs.length, 2);
  assert.deepEqual(c.lines(0), ["2026-12-01", "이번 기간 100회", "직전 기간 90회"]);
  assert.deepEqual(c.lines(1), ["2026-12-02", "이번 기간 200회"]);
  assert.equal(trendSvg(trend, { width: 640 }), c.svg);
});

// 세로축 눈금 글자(text-anchor=end)의 x 와 글자 수를 뽑는다.
function axisEndLabels(svg) {
  const re = /<text class="axis" x="([\d.]+)" y="[\d.]+" text-anchor="end">([^<]*)<\/text>/g;
  return [...svg.matchAll(re)]
    .filter((m) => /^[\d,]+$/.test(m[2])) // 날짜 라벨(end 정렬 끝 날짜)은 제외
    .map((m) => ({ x: Number(m[1]), text: m[2] }));
}

test("charts_axis_large_values_keep_tick_labels_inside_svg", () => {
  const trend = {
    label: "조회수",
    unit: "",
    current: [["2026-12-01", 1500000], ["2026-12-02", 100]],
    previous: [],
  };
  const labels = axisEndLabels(trendChart(trend, { width: 640 }).svg);
  assert.ok(labels.some((l) => l.text === "1,500,000"), "큰 눈금 글자가 있어야 한다");
  for (const l of labels) {
    assert.ok(l.x - l.text.length * 7 > 0, `눈금 ${l.text} 이 왼쪽 밖으로 나가면 안 된다 (x=${l.x})`);
  }
  const bars = barChart({ label: "월 수입", unit: "", current: [["2026-11", 1500000], ["2026-12", 100]] }, { width: 640 });
  for (const l of axisEndLabels(bars.svg)) {
    assert.ok(l.x - l.text.length * 7 > 0, `막대 눈금 ${l.text} 이 왼쪽 밖으로 나가면 안 된다 (x=${l.x})`);
  }
  // 마우스 올림 좌표도 새 여백을 따른다 (첫 점은 그림 영역 왼쪽 끝)
  assert.equal(trendChart(trend, { width: 640 }).xs[0], 75);
});

test("charts_axis_small_values_keep_original_left_margin", () => {
  const trend = { label: "조회수", unit: "", current: [["2026-12-01", 300], ["2026-12-02", 120]], previous: [] };
  const line = axisEndLabels(trendSvg(trend, { width: 640 }));
  assert.ok(line.length > 0);
  assert.ok(line.every((l) => l.x === 40), "짧은 눈금이면 여백은 지금 값(48) 그대로");
  const bars = axisEndLabels(barSvg({ label: "월 수입", unit: "", current: [["2026-11", 300], ["2026-12", 120]] }, { width: 640 }));
  assert.ok(bars.every((l) => l.x === 40), "막대도 짧은 눈금이면 여백 그대로");
});

test("charts_barChart_hover_lines_add_pending_settlement_line", () => {
  const trend = {
    label: "월 수입",
    unit: "원",
    current: [["2026-11", 1000], ["2026-12", 2000]],
    missing: { "2026-12": "작가와" },
  };
  const c = barChart(trend, { width: 640 });
  assert.equal(c.xs.length, 2);
  assert.ok(c.xs[0] < c.xs[1]);
  assert.deepEqual(c.lines(0), ["2026-11 · 1,000원"]);
  assert.deepEqual(c.lines(1), ["2026-12 · 2,000원", "값 없음: 작가와"]);
  assert.equal(barSvg(trend, { width: 640 }), c.svg);
});
