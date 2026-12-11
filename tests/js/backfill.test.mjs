// 과거 채우기 사이트 스크립트의 순수 함수 시험 (node --test 로 돌린다. 의존성 없음).
// 브라우저를 부르는 부분은 시험하지 않는다. 날짜 · 달 이동 · 누를 횟수 · 파일 이름만 본다.
import { test } from "node:test";
import assert from "node:assert/strict";
import { pacingMs } from "../../browser/lib.mjs";
import {
  backfillStartDate,
  calendarTitle,
  parseYearMonth,
  prevMonthClicks,
  adpostBackfillName,
} from "../../sites/adpost/backfill.mjs";
import {
  PERIOD_DAYS,
  prevPresses,
  prevPageId,
  shownAnchor,
  targetAnchors,
  parseCalendarHead,
  monthSteps,
  BACKFILL_TABLE_PAGES,
} from "../../sites/naver_blog/backfill.mjs";
import {
  backfillPageId,
  WINDOW_BUTTON,
} from "../../sites/wikidocs/backfill.mjs";
import {
  pickYearButtons,
  isActiveButton,
  backfillFileName,
  yearSelector,
  showsYear,
} from "../../sites/jakkawa/backfill.mjs";

test("lib_pacingMs_between_1500_and_3000", () => {
  assert.equal(pacingMs(0), 1500);
  assert.ok(pacingMs(0.999) < 3000);
  assert.ok(pacingMs(0.5) >= 1500 && pacingMs(0.5) < 3000);
});

test("adpost_backfillStartDate_yesterday_minus_days_minus_one", () => {
  // 관측일 2026-12-10 의 어제는 12-09. 90일이면 9월 11일부터.
  assert.equal(backfillStartDate("2026-12-10", 90), "2026-09-11");
  assert.equal(backfillStartDate("2026-12-10", 1), "2026-12-09");
});

test("adpost_backfillStartDate_caps_at_90_days", () => {
  assert.equal(backfillStartDate("2026-12-10", 365), "2026-09-11");
});

test("adpost_calendarTitle_no_leading_zeros", () => {
  assert.equal(calendarTitle("2026-09-11"), "2026년 9월 11일");
  assert.equal(calendarTitle("2026-12-01"), "2026년 12월 1일");
});

test("adpost_parseYearMonth_from_select_texts", () => {
  assert.deepEqual(parseYearMonth("2026년", "12월"), { year: 2026, month: 12 });
});

test("adpost_prevMonthClicks_counts_and_clamps", () => {
  const shown = { year: 2026, month: 12 };
  assert.equal(prevMonthClicks(shown, { year: 2026, month: 9 }), 3);
  assert.equal(prevMonthClicks(shown, { year: 2026, month: 12 }), 0);
  assert.equal(prevMonthClicks(shown, { year: 2026, month: 1 }), 4);
  assert.equal(prevMonthClicks(shown, { year: 2027, month: 1 }), 0);
});

test("adpost_backfillName_keeps_extension_only", () => {
  assert.equal(adpostBackfillName("report.csv"), "revenue_backfill.csv");
  assert.equal(adpostBackfillName("보고서.csv"), "revenue_backfill.csv");
  assert.equal(adpostBackfillName("noext"), "revenue_backfill");
});

test("naver_PERIOD_DAYS_is_15", () => {
  assert.equal(PERIOD_DAYS, 15);
});

test("naver_prevPresses_ceil_days_over_15_minus_one", () => {
  assert.equal(prevPresses(90), 5);
  assert.equal(prevPresses(15), 0);
  assert.equal(prevPresses(16), 1);
  assert.equal(prevPresses(1), 0);
});

test("naver_prevPageId_two_digit_suffix", () => {
  assert.equal(prevPageId("visit_pv", 1), "visit_pv_prev01");
  assert.equal(prevPageId("uv", 12), "uv_prev12");
});

test("naver_shownAnchor_reads_base_date", () => {
  assert.equal(shownAnchor("조회수 | 2026.12.09. 기준 | 367건"), "2026-12-09");
  assert.equal(shownAnchor("기준 없음"), null);
});

test("naver_targetAnchors_step_back_15_days", () => {
  // 「이전 기간 조회」는 하루씩만 움직여서(12-10 실측) 달력으로 15일씩 고른다
  assert.deepEqual(targetAnchors("2026-12-09", 3), ["2026-11-24", "2026-11-09", "2026-10-25"]);
  assert.deepEqual(targetAnchors("2026-01-10", 1), ["2025-12-26"]);
});

test("naver_parseCalendarHead_and_monthSteps", () => {
  const shown = parseCalendarHead("이전 달\n12\n2026\n최근 일");
  assert.deepEqual(shown, { year: 2026, month: 12 });
  assert.equal(monthSteps(shown, "2026-12-01"), 0);
  assert.equal(monthSteps(shown, "2026-10-25"), 2);
  assert.equal(monthSteps(shown, "2025-12-26"), 12);
  assert.equal(parseCalendarHead("머리 없음"), null);
});

test("naver_backfill_table_pages_are_the_three_visit_tables", () => {
  assert.deepEqual(BACKFILL_TABLE_PAGES, ["visit_pv", "visit", "uv"]);
});

const YEAR_BUTTONS = [
  ...["2022", "2023", "2024", "2025", "2026"].map((text) => ({
    text,
    className: text === "2026" ? "btn active" : "btn",
    pressed: null,
  })),
  { text: "전체", className: "btn", pressed: null },
  ...["2022", "2023", "2024", "2025", "2026"].map((text) => ({
    text,
    className: text === "2026" ? "btn selected" : "btn",
    pressed: null,
  })),
];

test("jakkawa_pickYearButtons_skips_active_and_non_year", () => {
  const picked = pickYearButtons(YEAR_BUTTONS);
  assert.equal(picked.length, 8);
  assert.deepEqual(
    picked.map((item) => item.year),
    ["2022", "2023", "2024", "2025", "2022", "2023", "2024", "2025"],
  );
  assert.deepEqual(
    picked.map((item) => item.table),
    [1, 1, 1, 1, 2, 2, 2, 2],
  );
});

test("jakkawa_pickYearButtons_index_counts_year_buttons_only", () => {
  const picked = pickYearButtons(YEAR_BUTTONS);
  // 「전체」 버튼은 셈에서 뺀다 — 두 번째 표의 첫 연도 버튼은 year 목록 index 5
  assert.equal(picked.find((item) => item.table === 2).index, 5);
  assert.equal(picked[0].index, 0);
});

test("jakkawa_pickYearButtons_presses_all_when_none_active", () => {
  const plain = YEAR_BUTTONS.map((button) => ({ ...button, className: "btn" }));
  assert.equal(pickYearButtons(plain).length, 10);
});

test("jakkawa_isActiveButton_by_class_or_aria_pressed", () => {
  assert.equal(isActiveButton("btn active", null), true);
  assert.equal(isActiveButton("btn selected", null), true);
  assert.equal(isActiveButton("btn", "true"), true);
  assert.equal(isActiveButton("btn", null), false);
});

test("jakkawa_backfillFileName_text_and_snapshot", () => {
  assert.equal(backfillFileName(1, "2024", "text"), "monthly_1_2024.txt");
  assert.equal(backfillFileName(2, "2023", "snapshot"), "monthly_2_2023.snap.txt");
});

test("jakkawa_yearSelector_uses_real_click_by_table_order", () => {
  // DOM click() 은 표를 못 바꿈(12-10 실측) — ego 실제 클릭 선택자
  assert.equal(yearSelector(1, "2025"), 'text="2025" >> nth=0');
  assert.equal(yearSelector(2, "2022"), 'text="2022" >> nth=1');
});

test("jakkawa_showsYear_checks_month_labels", () => {
  assert.equal(showsYear("월별기간 2501 2502", "2025"), true);
  assert.equal(showsYear("월별기간 2601 2602", "2025"), false);
});

test("wikidocs_backfillPageId_adds_d90_suffix", () => {
  assert.equal(backfillPageId("book_10001"), "book_10001_d90");
  assert.equal(WINDOW_BUTTON, "text=90일");
});
