// server/static/model.js 화면 모델 테스트. 계약 JSON 3개(tests/fixtures/api)를 그대로 읽는다.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  buildCollect,
  buildMenu,
  buildModel,
  buildNews,
  buildRetry,
  buildSettings,
  buildStatusRows,
  buildKicker,
  buildModel as buildModelForBanner,
  buildSummaryChips,
  formatTodayLine,
  buildTables,
  buildTabs,
  buildTrends,
  pickTrendOption,
  collectConfirmAll,
  collectConfirmSite,
  collectResultText,
  newsDayText,
  normalizeMissing,
} from "../../server/static/model.js";

const load = (name) => JSON.parse(readFileSync(new URL(`../fixtures/api/${name}`, import.meta.url), "utf8"));
const status = load("status.json");
const youtube = load("view_youtube.json");
const bookk = load("view_bookk_alert.json");

test("model_tabs_first_is_overview_then_status_sites_in_order", () => {
  const tabs = buildTabs(status);
  assert.deepEqual(tabs.map((t) => t.id), ["overview", "youtube", "bookk"]);
  assert.equal(tabs[0].name, "전체 요약");
  assert.equal(tabs[1].problem, false);
  assert.equal(tabs[2].problem, true);
});

test("model_header_counts_problems_and_shows_last_run", () => {
  const m = buildModel({ status, view: youtube, tab: "youtube", days: 30 });
  assert.equal(m.header.connected, true);
  assert.equal(m.header.problemCount, 1);
  assert.equal(m.header.badgeText, "1곳 확인 필요");
  assert.equal(m.header.lastRunText, "마지막 수집 2026-12-10 10:34");
});

test("model_days_marks_only_active_period_pressed", () => {
  const m = buildModel({ status, view: youtube, tab: "youtube", days: 30 });
  assert.deepEqual(m.days.map((d) => [d.value, d.pressed]), [[7, false], [30, true], [90, false]]);
  assert.equal(m.days[0].href, "#tab=youtube&days=7");
});

test("model_youtube_cards_trends_tables_and_raw", () => {
  const m = buildModel({ status, view: youtube, tab: "youtube", days: 30 });
  assert.equal(m.cards.length, 4);
  assert.equal(m.cards[0].display, "95,182");
  assert.equal(m.cards[0].tone, "ok");
  assert.equal(m.cards[2].tone, "fail");
  assert.equal(m.cards[3].tone, "neutral");
  assert.equal(m.trends[0].kind, "line");
  assert.equal(m.trends[0].previous.length, 3);
  assert.match(m.trends[0].summary, /직전 기간 합계/);
  const table = m.tables[0];
  assert.equal(table.columns[3].spark, true);
  assert.deepEqual(table.rows[0][3].values, [553, 774, 418, 626]);
  assert.equal(table.rows[0][1].text, "57,260");
  assert.deepEqual(m.raw.files, [{ name: "analytics_daily.json", url: "/raw/2026-12-10/youtube/analytics_daily.json" }]);
  assert.equal(m.statusRows.length, 1);
  assert.equal(m.statusRows[0].info.tone, "ok");
  assert.equal(m.statusRows[0].pages, "14/14");
});

test("model_bookk_alert_is_login_required_with_data_date", () => {
  const m = buildModel({ status, view: bookk, tab: "bookk", days: 30 });
  assert.equal(m.alert.tone, "fail");
  assert.equal(m.alert.icon, "lock");
  assert.equal(m.alert.label, "로그인 필요");
  assert.equal(m.alert.title, "로그인이 끊겨 오늘은 못 읽었어요");
  assert.equal(m.alert.dataAsOf, "아래 수치는 12-08 것");
  assert.deepEqual(m.trends, []);
  assert.deepEqual(m.raw.files, []);
  assert.equal(m.statusRows[0].missing, "12-09");
  assert.equal(m.statusRows[0].message, "자동 로그인 stopped: two_factor");
});

test("model_overview_cards_with_site_link_to_that_tab_and_bars_kind", () => {
  const overview = {
    tab: "overview",
    name: "전체 요약",
    subtitle: "7개 사이트",
    period: { days: 30 },
    alert: null,
    cards: [{ label: "유튜브 조회수", value: 48210, display: "48,210", delta_display: "↑ 12.4%", direction: "up", note: "", site: "youtube" }],
    trends: [{ label: "월 수입", unit: "원", kind: "bars", current: [["2026-07", 100], ["2026-08", 300]] }],
    breakdowns: [{ label: "수입 출처", note: "", items: [{ name: "부크크", value: 54300, display: "54,300", pct: 140 }] }],
    tables: [],
    raw: { date: "2026-12-10", files: [{ name: "x.json", url: "https://evil.example/x.json" }] },
  };
  const m = buildModel({ status, view: overview, tab: "overview", days: 30 });
  assert.equal(m.isOverview, true);
  assert.equal(m.cards[0].href, "#tab=youtube&days=30");
  assert.equal(m.trends[0].kind, "bars");
  assert.equal(m.trends[0].empty, false);
  assert.equal(m.breakdowns[0].items[0].pct, 100);
  assert.deepEqual(m.raw.files, [], "외부 주소는 버린다");
  assert.equal(m.statusRows.length, 2, "전체 요약은 사이트 전부의 상태 표");
});

test("model_both_responses_missing_gives_error_state_with_overview_only", () => {
  const m = buildModel({ status: null, view: null, tab: "youtube", days: 30 });
  assert.equal(m.header.connected, false);
  assert.equal(m.header.lastRunText, "서버에 연결 못 함");
  assert.equal(m.viewError, true);
  assert.equal(m.activeTab, "overview");
  assert.deepEqual(m.tabs.map((t) => t.id), ["overview"]);
  assert.equal(m.header.badgeText, "");
});

test("model_unknown_days_fall_back_to_30", () => {
  const m = buildModel({ status, view: youtube, tab: "youtube", days: 45 });
  assert.equal(m.activeDays, 30);
});

test("model_menu_overview_selects_dashboard_and_raw_scrolls_to_status", () => {
  const menu = buildMenu({ activeTab: "overview", activeDays: 30 });
  assert.deepEqual(menu.map((m) => m.label), ["대시보드", "수집 상태", "원본 보기", "지표 설정"]);
  assert.deepEqual(menu.map((m) => m.current), [true, false, false, false]);
  assert.equal(menu[1].href, "#tab=overview&days=30");
  assert.equal(menu[1].target, "status-section");
  assert.equal(menu[2].target, "status-section");
});

test("model_menu_site_tab_raw_scrolls_to_site_status", () => {
  const menu = buildMenu({ activeTab: "youtube", activeDays: 7 });
  assert.equal(menu[0].current, false);
  assert.equal(menu[1].href, "#tab=overview&days=7", "수집 상태는 항상 전체 요약에서");
  assert.equal(menu[2].href, "#tab=youtube&days=7");
  assert.equal(menu[2].target, "site-status");
});

test("model_status_rows_drop_message_when_ok_keeps_it_otherwise", () => {
  const s = structuredClone(status);
  s.sites[0].message = "지표 3394";
  const rows = buildStatusRows(s, null, 30);
  assert.equal(rows[0].info.key, "ok");
  assert.equal(rows[0].message, "");
  assert.notEqual(rows[1].message, "");
  assert.equal(rows[1].message, "자동 로그인 stopped: two_factor");
});

// ---------- 최근 소식 ----------

test("model_news_day_text_today_yesterday_and_month_day", () => {
  assert.equal(newsDayText("2026-12-10", "2026-12-10"), "오늘");
  assert.equal(newsDayText("2026-12-09", "2026-12-10"), "어제");
  assert.equal(newsDayText("2026-12-08", "2026-12-10"), "12월 8일");
  assert.equal(newsDayText("2026-12-08", null), "12월 8일");
  assert.equal(newsDayText("날짜 아님", "2026-12-10"), "날짜 아님");
});

test("model_news_items_keep_text_and_normalize_tone", () => {
  const raw = [
    { site: "bookk", mark: "부", tone: "fail", title: "부크크 로그인이 끊겼어요", when: "2026-12-10" },
    { site: "youtube", mark: "유", tone: "warn", title: "유튜브 일부만 읽힘", when: "2026-12-09" },
    { site: "jakkawa", mark: "작", tone: "weird", title: "작가와 누적 판매 +₩1,234", when: "2026-12-08" },
  ];
  const items = buildNews(raw, "2026-12-10");
  assert.deepEqual(
    items.map((n) => [n.mark, n.tone, n.title, n.whenText]),
    [
      ["부", "fail", "부크크 로그인이 끊겼어요", "오늘"],
      ["유", "warn", "유튜브 일부만 읽힘", "어제"],
      ["작", "info", "작가와 누적 판매 +₩1,234", "12월 8일"],
    ],
  );
});

test("model_news_missing_or_bad_input_gives_empty_list", () => {
  assert.deepEqual(buildNews(undefined, "2026-12-10"), []);
  assert.deepEqual(buildNews("nope", "2026-12-10"), []);
  assert.deepEqual(buildNews([null, 3], "2026-12-10"), []);
});

test("model_news_in_model_overview_only_from_view_and_site_tab_empty", () => {
  const withNews = { ...youtube, news: [{ site: "bookk", mark: "부", tone: "info", title: "t", when: "2026-12-09" }] };
  const overviewModel = buildModel({ status, view: withNews, tab: "overview", days: 30 });
  assert.equal(overviewModel.news.length, 1);
  assert.equal(overviewModel.news[0].whenText, "어제");
  const siteModel = buildModel({ status, view: youtube, tab: "youtube", days: 30 });
  assert.deepEqual(siteModel.news, []);
});

test("model_menu_settings_item_is_selected_in_settings_mode", () => {
  const menu = buildMenu({ activeTab: "overview", activeDays: 30, settings: true });
  assert.deepEqual(menu.map((m) => m.current), [false, false, false, true]);
  assert.equal(menu[3].href, "#tab=settings");
});

test("model_normalizeMissing_accepts_object_or_pairs", () => {
  assert.deepEqual(normalizeMissing({ "2026-12": ["작가와", "부크크"] }), { "2026-12": "작가와, 부크크" });
  assert.deepEqual(normalizeMissing([["2026-12", "작가와"]]), { "2026-12": "작가와" });
  assert.deepEqual(normalizeMissing(null), {});
});

test("model_buildCollect_states_follow_server_flags", () => {
  const st = {
    collect: { running: false, eligible: ["youtube", "bookk"] },
    sites: [{ id: "youtube", name: "유튜브" }, { id: "bookk", name: "부크크" }],
  };
  let c = buildCollect(st, false);
  assert.equal(c.enabled, true);
  assert.deepEqual(c.eligibleNames, ["유튜브", "부크크"]);
  assert.equal(buildCollect(null, false).enabled, false);
  c = buildCollect({ collect: { running: true, eligible: ["youtube"] } }, false);
  assert.equal(c.enabled, false);
  assert.equal(c.title, "수집 중…");
  c = buildCollect({ collect: { running: false, eligible: [] } }, false);
  assert.equal(c.enabled, false);
  assert.equal(c.title, "오늘 모두 수집됨");
  c = buildCollect({ collect: { running: false, eligible: ["youtube"] } }, true);
  assert.equal(c.enabled, false, "요청을 보낸 뒤에는 running 이 올 때까지 막는다");
});

test("model_collectConfirm_texts_name_sites_honestly", () => {
  assert.equal(
    collectConfirmAll(["부크크", "인스타그램"]),
    "오늘 아직 못 모은 사이트만 다시 모읍니다: 부크크, 인스타그램\n브라우저(ego lite)가 켜져 있어야 합니다.",
  );
  assert.match(collectConfirmSite("부크크"), /부크크/);
  assert.match(collectConfirmSite("부크크"), /오늘 못 모은 사이트 전부/);
});

test("model_collectResultText_gives_plain_words_for_each_answer", () => {
  assert.equal(collectResultText(202, { ok: true }), null);
  assert.match(collectResultText(409, { error: "이미 수집 중" }), /이미 수집 중$/);
  assert.match(collectResultText(403, null), /403/);
  assert.equal(collectResultText(0, null), "서버에 연결 못 함");
  assert.match(collectResultText(500, null), /500/);
});

test("model_buildRetry_enabled_only_for_eligible_site", () => {
  const st = { collect: { running: false, eligible: ["bookk"] } };
  assert.equal(buildRetry(st, "bookk", false).enabled, true);
  assert.equal(buildRetry(st, "youtube", false).enabled, false);
  assert.equal(buildRetry(st, "bookk", true).enabled, false);
});

test("model_buildSettings_marks_used_and_unused_keys", () => {
  const fields = {
    config: {
      overview: { cards: [{ label: "A", site: "youtube", key: "k.a", agg: "latest", format: "int" }] },
      sites: {
        youtube: {
          trends: [{ label: "조회수", key: "channel.youtube.views", agg: "sum_daily", unit: "회" }],
          tables: [{ label: "영상별", name_key: "t", columns: [{ label: "조회수", key: "v", agg: "latest_window", format: "int" }] }],
        },
      },
    },
    keys: [
      { site: "youtube", key: "k.a", rows: 3, first: "2026-12-01", last: "2026-12-03" },
      { site: "youtube", key: "x.unused", rows: 1, first: "2026-12-01", last: "2026-12-01" },
    ],
  };
  const s = buildSettings(fields, status);
  assert.equal(s.error, false);
  assert.equal(s.rows.length, 3);
  assert.deepEqual(s.rows[0], { tab: "전체 요약", group: "카드", label: "A", keys: "k.a", agg: "latest", format: "int" });
  assert.equal(s.rows[1].tab, "유튜브");
  assert.equal(s.dbRows[0].used, true);
  assert.equal(s.dbRows[1].used, false);
  assert.equal(buildSettings(null, status).error, true);
});

test("model_settings_mode_hides_tabs_and_days", () => {
  const fields = { config: { overview: {}, sites: {} }, keys: [] };
  const m = buildModel({ status, view: null, tab: "overview", days: 30, settings: true, fields });
  assert.equal(m.settings, true);
  assert.equal(m.tabs.length, 0);
  assert.equal(m.days.length, 0);
  assert.equal(m.menu[3].current, true);
});

test("model_tables_text_kind_is_not_right_aligned_or_sparked", () => {
  const [t] = buildTables([
    { label: "영상", columns: [{ label: "영상" }, { label: "게시일", kind: "text", align: "right" }], rows: [["a", "2026-12-01"]] },
  ]);
  assert.equal(t.columns[1].right, false);
  assert.equal(t.columns[1].spark, false);
  assert.equal(t.rows[0][1].text, "2026-12-01");
});

test("format_today_line_shows_korean_date_weekday_and_site_count", () => {
  assert.equal(formatTodayLine("2026-12-10", 7), "12월 10일 목요일 · 7개 사이트");
  assert.equal(formatTodayLine("2026-01-01", 0), "1월 1일 목요일 · 0개 사이트");
});

test("format_today_line_returns_empty_for_bad_day", () => {
  assert.equal(formatTodayLine(null, 7), "");
  assert.equal(formatTodayLine("어제", 7), "");
});

test("build_kicker_joins_category_label_and_subtitle", () => {
  assert.equal(buildKicker("channel", "공식 API"), "채널 · 공식 API");
  assert.equal(buildKicker("sales", "화면 읽기"), "판매 · 화면 읽기");
  assert.equal(buildKicker(undefined, "화면 읽기"), "채널 · 화면 읽기");
});

const INCOME_TREND = {
  label: "월 수입 합계",
  kind: "bars",
  unit: "원",
  current: [["2026-10", 300000], ["2026-11", 400000], ["2026-12", 500000]],
};

test("summary_chips_income_shows_last_bar_and_up_delta", () => {
  const [income] = buildSummaryChips([INCOME_TREND], { sites: [] }, []);
  assert.equal(income.label, "이번 달 수입");
  assert.equal(income.value, "₩500,000");
  assert.equal(income.detail, "↑ 25.0%");
  assert.equal(income.tone, "ok");
});

test("summary_chips_income_shows_down_delta_in_fail_tone", () => {
  const trend = { ...INCOME_TREND, current: [["2026-11", 400000], ["2026-12", 300000]] };
  const [income] = buildSummaryChips([trend], { sites: [] }, []);
  assert.equal(income.detail, "↓ 25.0%");
  assert.equal(income.tone, "fail");
});

test("summary_chips_income_falls_back_to_first_bars_trend", () => {
  const other = { label: "다른 막대", kind: "bars", unit: "건", current: [["12-09", 3], ["12-10", 6]] };
  const [income] = buildSummaryChips([{ label: "선", kind: "line", current: [["a", 1]] }, other], { sites: [] }, []);
  assert.equal(income.value, "₩6");
  assert.equal(income.detail, "↑ 100.0%");
});

test("summary_chips_income_without_trend_is_dash", () => {
  const [income] = buildSummaryChips([], { sites: [] }, []);
  assert.equal(income.value, "-");
  assert.equal(income.detail, "");
});

test("summary_chips_collect_all_ok_says_all_normal", () => {
  const status = { sites: [{ id: "a", name: "유튜브", status: "ok" }, { id: "b", name: "인스타", status: "ok" }] };
  const [, collect] = buildSummaryChips([], status, []);
  assert.equal(collect.label, "오늘 수집");
  assert.equal(collect.value, "2 / 2");
  assert.equal(collect.detail, "모두 정상");
  assert.equal(collect.tone, "ok");
});

test("summary_chips_collect_names_first_problem_site_with_label", () => {
  const status = {
    sites: [
      { id: "a", name: "유튜브", status: "ok" },
      { id: "b", name: "부크크", status: "login_required" },
      { id: "c", name: "위키독스", status: "timeout" },
    ],
  };
  const [, collect] = buildSummaryChips([], status, []);
  assert.equal(collect.value, "1 / 3");
  assert.equal(collect.detail, "부크크 로그인 필요 외 1곳");
  assert.equal(collect.tone, "fail");
});

test("summary_chips_collect_without_status_is_dash", () => {
  const [, collect] = buildSummaryChips([], null, []);
  assert.equal(collect.value, "-");
});

test("summary_chips_news_counts_items_or_none", () => {
  const news = [{ title: "a" }, { title: "b" }, { title: "c" }];
  const [, , withNews] = buildSummaryChips([], { sites: [] }, news);
  assert.equal(withNews.label, "최근 소식");
  assert.equal(withNews.value, "3건");
  const [, , none] = buildSummaryChips([], { sites: [] }, []);
  assert.equal(none.value, "없음");
});

test("model_title_overview_has_today_line_and_chips_site_has_kicker_and_category", () => {
  const status = {
    generated_at: "2026-12-10T10:31:00+09:00",
    sites: [{ id: "bookk", name: "부크크", status: "login_required" }, { id: "youtube", name: "유튜브", status: "ok" }],
  };
  const overview = buildModelForBanner({ status, view: { tab: "overview", name: "전체 요약", subtitle: "2개 사이트", cards: [], trends: [], news: [] }, tab: "overview", days: 30 });
  assert.equal(overview.title.todayText, "12월 10일 목요일 · 2개 사이트");
  assert.equal(overview.title.chips.length, 3);
  assert.equal(overview.title.kicker, "");

  const site = buildModelForBanner({
    status,
    view: { tab: "bookk", name: "부크크", subtitle: "화면 읽기", category: "sales", cards: [] },
    tab: "bookk",
    days: 30,
  });
  assert.equal(site.title.category, "sales");
  assert.equal(site.title.kicker, "판매 · 화면 읽기");
  assert.equal(site.title.todayText, "");
  assert.deepEqual(site.title.chips, []);

  const legacy = buildModelForBanner({ status, view: { tab: "youtube", name: "유튜브", subtitle: "공식 API", cards: [] }, tab: "youtube", days: 30 });
  assert.equal(legacy.title.category, "channel");
});

test("model_summary_chips_counts_only_sites_run_today", () => {
  // 오늘(generated_at) 실행하지 않은 사이트는 정상이어도 「오늘 아직 안 모음」으로 센다
  const status = {
    generated_at: "2026-12-11T09:00:00",
    sites: [
      { id: "a", name: "가", status: "ok", last_finished_at: "2026-12-11T08:31:00+09:00" },
      { id: "b", name: "나", status: "ok", last_finished_at: "2026-12-10T10:31:00+09:00" },
    ],
  };
  const [, collect] = buildSummaryChips([], status, []);
  assert.equal(collect.value, "1 / 2");
  assert.equal(collect.detail, "나 오늘 아직 안 모음");
  assert.equal(collect.tone, "fail");
});

test("model_summary_chips_income_in_progress_month_shows_previous_month", () => {
  // 오늘이 속한 달은 진행 중 — % 대신 지난달 값
  const trend = { label: "월 수입 합계", kind: "bars", unit: "원", current: [["2026-11", 8000], ["2026-12", 3000]], previous: [] };
  const [income] = buildSummaryChips([trend], { generated_at: "2026-12-10T09:00:00", sites: [] }, []);
  assert.equal(income.value, "₩3,000");
  assert.equal(income.detail, "12월 진행 중 · 지난달 ₩8,000");
  assert.equal(income.tone, "neutral");
});

// 선택 지표 추이(options): 버튼으로 고른 지표만 그린다. 최상위 값은 첫 지표(옛 화면 호환).
const OPTION_TREND = {
  label: "방문 추이",
  kind: "line",
  unit: "회",
  current: [["2026-12-09", 5]],
  previous: [["2026-11-09", 3]],
  options: [
    { label: "조회수", unit: "회", current: [["2026-12-09", 5]], previous: [["2026-11-09", 3]] },
    { label: "순방문자", unit: "명", current: [["2026-12-09", 2]], previous: [] },
    { label: "방문 횟수", unit: "회", current: [], previous: [] },
  ],
};

test("buildTrends 선택 지표는 지표마다 값 · 단위 · 빈 여부를 갖고 최상위는 첫 지표와 같다", () => {
  const [t] = buildTrends([OPTION_TREND]);
  assert.equal(t.options.length, 3);
  assert.equal(t.options[1].unit, "명");
  assert.equal(t.options[1].empty, false);
  assert.equal(t.options[2].empty, true);
  assert.deepEqual(t.current, t.options[0].current);
  assert.deepEqual(t.previous, t.options[0].previous);
});

test("pickTrendOption 은 고른 라벨의 지표를, 없으면 첫 지표를 고른다", () => {
  const [t] = buildTrends([OPTION_TREND]);
  assert.equal(pickTrendOption(t, "순방문자").label, "순방문자");
  assert.equal(pickTrendOption(t, undefined).label, "조회수");
  assert.equal(pickTrendOption(t, "없는 지표").label, "조회수");
});

test("pickTrendOption 은 선택 지표가 없는 추이를 그대로 돌려준다", () => {
  const [plain] = buildTrends([{ label: "조회수", kind: "line", unit: "회", current: [["2026-12-09", 5]], previous: [] }]);
  assert.equal(plain.options, undefined);
  assert.equal(pickTrendOption(plain, "아무거나"), plain);
});

test("buildTrends 월별 막대 선택 지표는 지표마다 막대 종류 · 직전 기간 없음 · 단위를 갖는다", () => {
  const [t] = buildTrends([
    {
      label: "월 추이",
      kind: "bars",
      unit: "원",
      current: [["2026-10", 700], ["2026-11", 1500]],
      previous: [],
      options: [
        { label: "정산", unit: "원", current: [["2026-10", 700], ["2026-11", 1500]], previous: [] },
        { label: "판매 부수", unit: "부", current: [["2026-11", 13]], previous: [] },
      ],
    },
  ]);
  const picked = pickTrendOption(t, "판매 부수");
  assert.equal(picked.label, "판매 부수");
  assert.equal(picked.kind, "bars");
  assert.equal(picked.unit, "부");
  assert.deepEqual(picked.current, [["2026-11", 13]]);
  assert.deepEqual(picked.previous, []);
  assert.equal(picked.empty, false);
  assert.equal(pickTrendOption(t, "정산").unit, "원");
});
