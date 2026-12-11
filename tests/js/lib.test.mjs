// browser/lib.mjs 순수 함수 테스트 (node --test 로 돌린다. 의존성 없음).
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  isLoginUrl,
  fileName,
  safeName,
  downloadName,
  shortError,
  normalizeCharts,
  chartKey,
} from "../../browser/lib.mjs";

test("lib_isLoginUrl_matches_sign_substring", () => {
  assert.equal(isLoginUrl("https://example.com/?login", ["?login"]), true);
  assert.equal(isLoginUrl("https://example.com/accounts/login", ["/login"]), true);
});

test("lib_isLoginUrl_false_without_sign_or_empty_signs", () => {
  assert.equal(isLoginUrl("https://example.com/studio", ["?login"]), false);
  assert.equal(isLoginUrl("https://example.com/?login", []), false);
});

test("lib_fileName_by_kind", () => {
  assert.equal(fileName("p1", "text"), "p1.txt");
  assert.equal(fileName("p1", "snapshot"), "p1.snap.txt");
  assert.equal(fileName("p1", "screenshot"), "p1.png");
});

test("lib_fileName_unknown_kind_throws", () => {
  assert.throws(() => fileName("p1", "video"));
});

test("lib_safeName_replaces_unsafe_chars", () => {
  assert.equal(safeName("a b/c:d.txt"), "a_b_c_d.txt");
  assert.equal(safeName("keep-me_1.2"), "keep-me_1.2");
});

test("lib_safeName_replaces_hangul", () => {
  assert.equal(safeName("보고서.csv"), "___.csv");
});

test("lib_safeName_max_80_chars", () => {
  assert.equal(safeName("a".repeat(200)).length, 80);
});

test("lib_safeName_never_empty", () => {
  assert.equal(safeName("").length, 1);
});

test("lib_downloadName_joins_id_and_safe_name", () => {
  assert.equal(downloadName("p1", "report 1.xlsx"), "p1__report_1.xlsx");
});

test("lib_shortError_first_line_only", () => {
  assert.equal(shortError(new Error("first line\nsecond line")), "first line");
});

test("lib_shortError_max_200_chars", () => {
  assert.equal(shortError(new Error("x".repeat(500))).length, 200);
});

test("lib_shortError_accepts_non_error", () => {
  assert.equal(shortError("plain text"), "plain text");
});

test("lib_fileName_chart_kind_is_chart_json", () => {
  assert.equal(fileName("book_10001", "chart"), "book_10001.chart.json");
});

test("lib_normalizeCharts_non_array_is_empty", () => {
  assert.deepEqual(normalizeCharts(undefined), []);
  assert.deepEqual(normalizeCharts({ type: "line" }), []);
});

test("lib_normalizeCharts_keeps_numbers_and_nulls_drops_others", () => {
  const out = normalizeCharts([
    {
      type: "line",
      labels: ["11/10", 2, null],
      datasets: [{ label: "페이지뷰", data: [1, "x", null, 2.5, NaN, { x: 1 }] }],
    },
  ]);
  assert.deepEqual(out, [
    {
      type: "line",
      labels: ["11/10", "2", ""],
      datasets: [{ label: "페이지뷰", data: [1, null, null, 2.5, null, null] }],
    },
  ]);
});

test("lib_normalizeCharts_missing_fields_become_empty", () => {
  assert.deepEqual(normalizeCharts([{}]), [{ type: "", labels: [], datasets: [] }]);
});

test("lib_chartKey_changes_when_labels_change", () => {
  const a = normalizeCharts([{ type: "line", labels: ["11/10", "11/11"], datasets: [] }]);
  const b = normalizeCharts([{ type: "line", labels: ["11/10", "11/12"], datasets: [] }]);
  assert.notEqual(chartKey(a), chartKey(b));
  assert.equal(chartKey(a), chartKey(a));
});
