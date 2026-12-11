// 서버 응답(/api/status · /api/view) → 화면이 그릴 것 목록. DOM 없이 시험되는 순수 함수.
// 서버 값은 여기서 모양을 확인하고 정규화한다. 글자는 그대로 두고, 화면(app.js)이 textContent 로 넣는다.

import {
  DAY_CHOICES,
  DEFAULT_DAYS,
  OVERVIEW_TAB,
  SETTINGS_TAB,
  buildHash,
  fmtDateTime,
  fmtInt,
  fmtShortDate,
  isProblem,
  safeRawUrl,
  statusInfo,
} from "./format.js";
import { trendSummary } from "./charts.js";

const TONE_BY_DIRECTION = { up: "ok", down: "fail" };
const NEWS_TONES = ["fail", "warn", "info"];
const DAY_RE = /^(\d{4})-(\d{2})-(\d{2})$/;
const DAY_MS = 86400000;

/**
 * 「2026-12-08」 → 「12월 8일」. 기준일(today, 「2026-12-10」)과 비교해 오늘 · 어제를 붙인다.
 * 날짜 모양이 아니면 그대로 보인다.
 * @param {unknown} day 소식 날짜
 * @param {string | null} today 기준일(없으면 날짜만)
 * @returns {string} 화면 글자
 */
export function newsDayText(day, today) {
  const text = String(day ?? "");
  const m = DAY_RE.exec(text);
  if (!m) return text;
  const monthDay = `${Number(m[2])}월 ${Number(m[3])}일`;
  const t = today ? DAY_RE.exec(String(today)) : null;
  if (!t) return monthDay;
  const diff = Math.round(
    (Date.UTC(Number(t[1]), Number(t[2]) - 1, Number(t[3])) -
      Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]))) / DAY_MS,
  );
  if (diff === 0) return "오늘";
  if (diff === 1) return "어제";
  return monthDay;
}

/**
 * 최근 소식 목록. 알 수 없는 색은 알림(info)으로 본다.
 * @param {unknown} raw 뷰의 news
 * @param {string | null} today 기준일 「YYYY-MM-DD」
 * @returns {{mark: string, tone: string, title: string, when: string, whenText: string}[]} 소식
 */
export function buildNews(raw, today) {
  if (!Array.isArray(raw)) return [];
  return raw
    .filter((n) => n !== null && typeof n === "object")
    .map((n) => ({
      mark: String(n.mark ?? ""),
      tone: NEWS_TONES.includes(n.tone) ? n.tone : "info",
      title: String(n.title ?? ""),
      when: String(n.when ?? ""),
      whenText: newsDayText(n.when, today),
    }));
}

/**
 * 서버 시각(「2026-12-10T10:34:51」)에서 날짜 부분만. 없으면 null.
 * @param {unknown} iso 서버 시각 문자열
 * @returns {string | null} 「YYYY-MM-DD」
 */
function dayOf(iso) {
  const m = /^(\d{4}-\d{2}-\d{2})/.exec(String(iso ?? ""));
  return m ? m[1] : null;
}

/**
 * 「[라벨, 숫자]」 쌍 목록만 남긴다.
 * @param {unknown} raw 서버의 쌍 목록
 * @returns {[string, number][]} 정규화된 쌍
 */
function normalizePairs(raw) {
  if (!Array.isArray(raw)) return [];
  return raw
    .filter((p) => Array.isArray(p) && p.length >= 2 && Number.isFinite(Number(p[1])))
    .map((p) => [String(p[0]), Number(p[1])]);
}

/**
 * 탭 목록. 첫 탭은 전체 요약, 나머지는 status.sites 순서.
 * @param {object | null} status /api/status 응답 (실패면 null)
 * @returns {{id: string, name: string, problem: boolean}[]} 탭
 */
export function buildTabs(status) {
  const tabs = [{ id: OVERVIEW_TAB, name: "전체 요약", problem: false }];
  const sites = Array.isArray(status?.sites) ? status.sites : [];
  for (const site of sites) {
    tabs.push({
      id: String(site.id),
      name: String(site.name ?? site.id),
      problem: isProblem(site.status),
    });
  }
  return tabs;
}

/**
 * 머리 띠: 마지막 수집 시각 · 문제 배지.
 * @param {object | null} status /api/status 응답
 * @returns {{connected: boolean, lastRunText: string, problemCount: number, badgeText: string}} 머리 띠
 */
export function buildHeader(status) {
  if (!status) {
    return { connected: false, lastRunText: "서버에 연결 못 함", problemCount: 0, badgeText: "" };
  }
  const finished = status.last_run?.finished_at ?? status.generated_at;
  const count = Number(status.problem_count) || 0;
  return {
    connected: true,
    lastRunText: finished ? `마지막 수집 ${fmtDateTime(finished)}` : "아직 수집 기록 없음",
    problemCount: count,
    badgeText: count > 0 ? `${count}곳 확인 필요` : "",
  };
}

/**
 * 경고 띠 (로그인 끊김 등). alert 가 없으면 null.
 * @param {object | null | undefined} alert 뷰의 alert 값
 * @returns {{icon: string, tone: string, label: string, title: string, detail: string, dataAsOf: string} | null} 경고 띠
 */
export function buildAlert(alert) {
  if (!alert || typeof alert !== "object") return null;
  const info = statusInfo(alert.status);
  return {
    icon: info.icon,
    tone: info.tone,
    label: info.label,
    title: String(alert.title ?? info.label),
    detail: String(alert.detail ?? ""),
    dataAsOf: alert.data_as_of ? `아래 수치는 ${fmtShortDate(alert.data_as_of)} 것` : "",
  };
}

/**
 * 지표 카드. site 가 있으면 누르면 그 사이트 탭으로 간다.
 * @param {unknown} cards 뷰의 cards
 * @param {number} days 현재 기간
 * @returns {object[]} 카드 목록
 */
export function buildCards(cards, days) {
  if (!Array.isArray(cards)) return [];
  return cards.map((c) => ({
    label: String(c.label ?? ""),
    display: c.display == null || c.display === "" ? "-" : String(c.display),
    delta: String(c.delta_display ?? ""),
    tone: TONE_BY_DIRECTION[c.direction] ?? "neutral",
    note: String(c.note ?? ""),
    href: c.site ? buildHash({ tab: String(c.site), days }) : null,
  }));
}

/**
 * 추이 목록. kind 가 bars 면 막대, 아니면 선(직전 기간 점선 포함).
 * @param {unknown} trends 뷰의 trends
 * @returns {object[]} 추이 목록
 */
export function buildTrends(trends) {
  if (!Array.isArray(trends)) return [];
  return trends.map((t) => {
    const base = trendOf(t);
    if (!Array.isArray(t.options) || !t.options.length) return base;
    // 선택 지표: 버튼마다 같은 모양의 추이. 최상위 값은 첫 지표와 같다.
    return { ...base, options: t.options.map((o) => trendOf({ label: o.label, unit: o.unit, kind: t.kind, current: o.current, previous: o.previous })) };
  });
}

/**
 * 추이 한 줄(값 · 요약 · 빈 여부)을 만든다.
 * @param {object} t 뷰의 추이 또는 선택 지표 하나
 * @returns {object} 그릴 추이
 */
function trendOf(t) {
  const trend = {
    label: String(t.label ?? ""),
    unit: String(t.unit ?? ""),
    kind: t.kind === "bars" ? "bars" : "line",
    current: normalizePairs(t.current),
    previous: t.kind === "bars" ? [] : normalizePairs(t.previous),
    missing: normalizeMissing(t.missing),
  };
  return { ...trend, summary: trendSummary(trend), empty: trend.current.length === 0 };
}

/**
 * 추이 카드에서 지금 그릴 지표. 선택 지표가 없는 추이는 자기 자신, 있으면 고른 라벨(없으면 첫 지표).
 * @param {object} trend buildTrends 의 추이 항목
 * @param {string | undefined} chosen 고른 지표 라벨
 * @returns {object} 그릴 값 (label · unit · kind · current · previous · summary · empty)
 */
export function pickTrendOption(trend, chosen) {
  const options = Array.isArray(trend.options) ? trend.options : [];
  if (!options.length) return trend;
  return options.find((o) => o.label === chosen) ?? options[0];
}

/**
 * 구성 막대 목록 (유입 경로 · 책별 등).
 * @param {unknown} breakdowns 뷰의 breakdowns
 * @returns {object[]} 구성 목록
 */
export function buildBreakdowns(breakdowns) {
  if (!Array.isArray(breakdowns)) return [];
  return breakdowns.map((b) => ({
    label: String(b.label ?? ""),
    note: String(b.note ?? ""),
    items: (Array.isArray(b.items) ? b.items : []).map((it) => {
      const pct = Number(it.pct);
      return {
        name: String(it.name ?? ""),
        display: it.display == null ? fmtInt(it.value) : String(it.display),
        pct: Number.isFinite(pct) ? Math.min(100, Math.max(0, pct)) : 0,
      };
    }),
  }));
}

/**
 * 항목 표. spark 열의 칸은 숫자 목록(추세선), 나머지는 글.
 * @param {unknown} tables 뷰의 tables
 * @returns {object[]} 표 목록
 */
export function buildTables(tables) {
  if (!Array.isArray(tables)) return [];
  return tables.map((t) => {
    const columns = (Array.isArray(t.columns) ? t.columns : []).map((c) => ({
      label: String(c.label ?? ""),
      // kind 가 text 면 글자 열: 왼쪽 정렬, 숫자 형식을 쓰지 않는다 (예: 영상별 표의 게시일)
      right: c.align === "right" && c.kind !== "text",
      spark: c.kind === "spark",
    }));
    const rows = (Array.isArray(t.rows) ? t.rows : [])
      .filter((r) => Array.isArray(r))
      .map((r) => {
        const rowName = r[0] == null ? "" : String(r[0]);
        return columns.map((col, i) => {
          const cell = r[i];
          if (col.spark) {
            const values = Array.isArray(cell) ? cell.map(Number).filter(Number.isFinite) : [];
            return { spark: true, values, label: `${rowName} ${col.label}` };
          }
          return { spark: false, text: cell == null ? "" : String(cell) };
        });
      });
    return { label: String(t.label ?? ""), note: String(t.note ?? ""), columns, rows };
  });
}

/**
 * 수집 상태 행. 탭 화면은 그 사이트 한 줄만.
 * @param {object | null} status /api/status 응답
 * @param {string | null} onlyTab 사이트 탭 id (전체 요약이면 null)
 * @param {number} days 현재 기간
 * @returns {object[]} 상태 행 목록
 */
export function buildStatusRows(status, onlyTab, days) {
  const sites = Array.isArray(status?.sites) ? status.sites : [];
  return sites
    .filter((s) => onlyTab == null || String(s.id) === onlyTab)
    .map((s) => {
      const missing = Array.isArray(s.missing_days) ? s.missing_days.map(String) : [];
      const info = statusInfo(s.status);
      return {
        id: String(s.id),
        name: String(s.name ?? s.id),
        info,
        lastOk: s.last_ok ? String(s.last_ok) : "-",
        pages: `${Number(s.pages_ok) || 0}/${Number(s.pages_total) || 0}`,
        metrics: fmtInt(s.metrics_count),
        missing: missing.length ? missing.map(fmtShortDate).join(", ") : "없음",
        // 정상(ok)이면 메시지를 찍지 않는다 — 줄 본문이 이미 마지막 성공 · 지표 수를 보인다.
        message: info.key === "ok" ? "" : String(s.message ?? ""),
        href: buildHash({ tab: String(s.id), days }),
      };
    });
}

/**
 * 원본 파일 목록. 허용되지 않은 주소는 버린다.
 * @param {object | null | undefined} raw 뷰의 raw
 * @returns {{date: string, files: {name: string, url: string}[]}} 원본
 */
export function buildRaw(raw) {
  const files = [];
  for (const f of Array.isArray(raw?.files) ? raw.files : []) {
    const url = safeRawUrl(f?.url);
    if (url !== null) files.push({ name: String(f.name ?? ""), url });
  }
  return { date: raw?.date ? String(raw.date) : "", files };
}

/**
 * 왼쪽 메뉴 항목. 대시보드는 전체 요약 탭, 수집 상태는 전체 요약의 상태 표, 원본 보기는 현재 탭의 수집 상태·원본 구획으로 간다.
 * target 은 스크롤할 요소 id (없으면 null).
 * @param {{activeTab: string, activeDays: number}} input 현재 탭 id · 기간
 * @returns {{label: string, href: string, current: boolean, tab: string, target: string | null}[]} 메뉴 항목
 */
export function buildMenu({ activeTab, activeDays, settings = false }) {
  const isOverview = activeTab === OVERVIEW_TAB;
  const overviewHref = buildHash({ tab: OVERVIEW_TAB, days: activeDays });
  return [
    { label: "대시보드", href: overviewHref, current: !settings && isOverview, tab: OVERVIEW_TAB, target: null },
    { label: "수집 상태", href: overviewHref, current: false, tab: OVERVIEW_TAB, target: "status-section" },
    {
      label: "원본 보기",
      href: buildHash({ tab: activeTab, days: activeDays }),
      current: false,
      tab: activeTab,
      target: isOverview ? "status-section" : "site-status",
    },
    { label: "지표 설정", href: `#tab=${SETTINGS_TAB}`, current: settings, tab: SETTINGS_TAB, target: null },
  ];
}

/**
 * 막대별 「값 없음」 출처 이름. 배열 [[기간, 이름], …] 또는 {기간: 이름 · 이름 목록} 둘 다 받는다.
 * @param {unknown} raw 응답의 missing
 * @returns {Record<string, string>} {기간: 「이름, 이름」}
 */
export function normalizeMissing(raw) {
  const out = {};
  const put = (period, names) => {
    const text = (Array.isArray(names) ? names : [names]).map((n) => String(n ?? "")).filter(Boolean).join(", ");
    if (text) out[String(period)] = text;
  };
  if (Array.isArray(raw)) {
    for (const pair of raw) if (Array.isArray(pair) && pair.length >= 2) put(pair[0], pair[1]);
  } else if (raw && typeof raw === "object") {
    for (const [period, names] of Object.entries(raw)) put(period, names);
  }
  return out;
}

/**
 * 「지금 수집」 상태. status.collect 가 없으면 비활성. pending 은 요청을 보낸 뒤 running 이 올 때까지.
 * @param {object | null} status /api/status 응답
 * @param {boolean} pending 요청을 보내고 아직 running 을 확인하지 못했는지
 * @returns {{label: string, enabled: boolean, title: string, running: boolean, eligibleNames: string[]}} 버튼 상태
 */
export function buildCollect(status, pending) {
  const collect = status?.collect;
  if (!collect || typeof collect !== "object") {
    return { label: "지금 수집", enabled: false, title: "수집 기능 정보 없음", running: false, eligibleNames: [] };
  }
  const running = collect.running === true || pending === true;
  const names = eligibleNames(status);
  if (running) return { label: "수집 중…", enabled: false, title: "수집 중…", running: true, eligibleNames: names };
  if (names.length === 0) return { label: "지금 수집", enabled: false, title: "오늘 모두 수집됨", running: false, eligibleNames: [] };
  return {
    label: "지금 수집",
    enabled: true,
    title: "오늘 아직 못 모은 사이트를 모읍니다",
    running: false,
    eligibleNames: names,
  };
}

/**
 * 사이트 탭의 「다시 수집」 버튼 상태. 그 사이트가 오늘 못 모은 목록에 있을 때만 켠다.
 * @param {object | null} status /api/status 응답
 * @param {string} siteId 사이트 탭 id
 * @param {boolean} pending 요청을 보내고 아직 running 을 확인하지 못했는지
 * @returns {{enabled: boolean, title: string}} 버튼 상태
 */
export function buildRetry(status, siteId, pending) {
  const collect = status?.collect;
  if (!collect || typeof collect !== "object") return { enabled: false, title: "수집 기능 정보 없음" };
  if (collect.running === true || pending === true) return { enabled: false, title: "수집 중…" };
  if (!eligibleSiteIds(status).includes(siteId)) return { enabled: false, title: "오늘 모두 수집됨" };
  return { enabled: true, title: "오늘 못 모은 사이트 전부를 다시 모읍니다" };
}

/**
 * 전체 수집 확인 창 문구 (오늘 못 모은 사이트 이름).
 * @param {string[]} names 사이트 이름 목록
 * @returns {string} 확인 창 글
 */
export function collectConfirmAll(names) {
  return `오늘 아직 못 모은 사이트만 다시 모읍니다: ${names.join(", ")}\n브라우저(ego lite)가 켜져 있어야 합니다.`;
}

/**
 * 사이트 탭 「다시 수집」 확인 창 문구. 서버는 못 모은 사이트 전부를 모으므로 그렇게 적는다.
 * @param {string} siteName 누른 사이트 이름
 * @returns {string} 확인 창 글
 */
export function collectConfirmSite(siteName) {
  return `${siteName} 탭에서 누르셨어요. 서버는 오늘 못 모은 사이트 전부를 다시 모읍니다.\n브라우저(ego lite)가 켜져 있어야 합니다.`;
}

/**
 * 수집 요청 응답을 머리 띠에 보일 짧은 글로 바꾼다. 시작(202)은 null (글 없음).
 * @param {number} httpStatus 응답 상태 코드 (연결 실패는 0)
 * @param {object | null} body 응답 JSON
 * @returns {string | null} 보일 글
 */
export function collectResultText(httpStatus, body) {
  if (httpStatus === 202) return null;
  if (httpStatus === 0) return "서버에 연결 못 함";
  if (httpStatus === 409) return `수집을 시작하지 않았어요: ${String(body?.error ?? "이미 수집 중")}`;
  if (httpStatus === 403) return "수집을 시작하지 않았어요: 요청이 거부됨 (403)";
  return `수집을 시작하지 못했어요 (${httpStatus})`;
}

function eligibleSiteIds(status) {
  const list = status?.collect?.eligible;
  return Array.isArray(list) ? list.map(String) : [];
}

function eligibleNames(status) {
  const sites = Array.isArray(status?.sites) ? status.sites : [];
  return eligibleSiteIds(status).map((id) => {
    const site = sites.find((x) => String(x.id) === id);
    return String(site?.name ?? id);
  });
}

function siteName(status, id) {
  const site = (Array.isArray(status?.sites) ? status.sites : []).find((x) => String(x.id) === id);
  return String(site?.name ?? id);
}

function uniqueJoin(values) {
  return [...new Set(values.filter((v) => v !== undefined && v !== null && v !== "").map(String))].join(", ");
}

const SECTION_GROUPS = [
  ["cards", "카드"],
  ["trends", "추이"],
  ["breakdowns", "구성"],
  ["tables", "표"],
];

/**
 * 설정 한 항목이 쓰는 지표 키 목록 (표는 이름 키 + 열 키들).
 * @param {object} entry 설정 항목
 * @param {string} section cards · trends · breakdowns · tables
 * @returns {string[]} 지표 키
 */
function entryKeys(entry, section) {
  if (section === "tables") {
    const cols = Array.isArray(entry.columns) ? entry.columns : [];
    return [entry.name_key, ...cols.map((c) => c?.key)].filter((k) => typeof k === "string" && k);
  }
  const sources = Array.isArray(entry.sources) ? entry.sources.map((s) => s?.key) : [];
  return [entry.key, ...sources].filter((k) => typeof k === "string" && k);
}

/**
 * 설정 화면 모델: 탭별 항목 표 + DB 에 있는 지표 표(사용 중 · 미사용).
 * @param {object | null} fields /api/fields 응답 ({config, keys})
 * @param {object | null} status /api/status 응답 (탭 이름)
 * @returns {{error: boolean, rows: object[], dbRows: object[]}} 설정 화면 글
 */
export function buildSettings(fields, status) {
  const cfg = fields?.config;
  if (!cfg || typeof cfg !== "object") return { error: true, rows: [], dbRows: [] };
  const scopes = [{ name: "전체 요약", data: cfg.overview }];
  const sites = cfg.sites && typeof cfg.sites === "object" ? cfg.sites : {};
  for (const [id, data] of Object.entries(sites)) scopes.push({ name: siteName(status, id), data });

  const used = new Set();
  const rows = [];
  for (const scope of scopes) {
    for (const [section, group] of SECTION_GROUPS) {
      const list = Array.isArray(scope.data?.[section]) ? scope.data[section] : [];
      for (const entry of list) {
        if (!entry || typeof entry !== "object") continue;
        const keys = entryKeys(entry, section);
        keys.forEach((k) => used.add(k));
        const cols = section === "tables" && Array.isArray(entry.columns) ? entry.columns : [];
        rows.push({
          tab: scope.name,
          group,
          label: String(entry.label ?? ""),
          keys: keys.join(", "),
          agg: section === "tables" ? uniqueJoin(cols.map((c) => c?.agg)) : String(entry.agg ?? ""),
          format: section === "tables" ? uniqueJoin(cols.map((c) => c?.format)) : String(entry.format ?? entry.unit ?? ""),
        });
      }
    }
  }
  const dbRows = (Array.isArray(fields.keys) ? fields.keys : []).map((k) => {
    const key = String(k?.key ?? "");
    return {
      site: String(k?.site ?? ""),
      key,
      rows: fmtInt(k?.rows),
      first: k?.first ? String(k.first) : "-",
      last: k?.last ? String(k.last) : "-",
      used: used.has(key),
    };
  });
  return { error: false, rows, dbRows };
}


/**
 * 화면 전체 모델.
 * @param {{status: object | null, view: object | null, tab: string, days: number, settings?: boolean, fields?: object | null, collectPending?: boolean}} input 서버 응답과 현재 상태 (settings 면 지표 설정 화면)
 * @returns {object} 그릴 것 목록 (머리 띠 · 메뉴 · 탭 · 기간 · 경고 · 카드 · 추이 · 구성 · 표 · 상태 · 원본 · 설정)
 */
export function buildModel({ status, view, tab, days, settings = false, fields = null, collectPending = false }) {
  const tabs = buildTabs(status);
  const activeTab = tabs.some((t) => t.id === tab) ? tab : OVERVIEW_TAB;
  const activeDays = DAY_CHOICES.includes(days) ? days : DEFAULT_DAYS;
  const isOverview = activeTab === OVERVIEW_TAB;
  const activeName = tabs.find((t) => t.id === activeTab)?.name ?? "전체 요약";
  const periodDays = view?.period?.days ?? activeDays;
  const common = {
    header: buildHeader(status),
    menu: buildMenu({ activeTab, activeDays, settings }),
    collect: buildCollect(status, collectPending),
    activeTab,
    activeDays,
  };

  if (settings) {
    return {
      ...common,
      settings: true,
      settingsData: buildSettings(fields, status),
      tabs: [],
      days: [],
      isOverview: false,
      title: { name: "지표 설정", subtitle: "읽기 전용", periodText: "" },
      viewError: false,
      alert: null,
      cards: [],
      trends: [],
      breakdowns: [],
      tables: [],
      statusRows: [],
      news: [],
      raw: { date: "", files: [] },
    };
  }

  const alert = buildAlert(view?.alert);
  const sites = Array.isArray(status?.sites) ? status.sites : [];
  return {
    ...common,
    settings: false,
    tabs: tabs.map((t) => ({
      id: t.id,
      name: t.name,
      active: t.id === activeTab,
      problem: t.problem,
      href: buildHash({ tab: t.id, days: activeDays }),
    })),
    days: DAY_CHOICES.map((d) => ({
      value: d,
      label: `${d}일`,
      pressed: d === activeDays,
      href: buildHash({ tab: activeTab, days: d }),
    })),
    isOverview,
    title: {
      name: String(view?.name ?? activeName),
      subtitle: String(view?.subtitle ?? ""),
      periodText: `지난 ${periodDays}일`,
      category: view?.category === "sales" ? "sales" : "channel",
      kicker: isOverview ? "" : buildKicker(view?.category, view?.subtitle),
      todayText: isOverview ? formatTodayLine(dayOf(status?.generated_at), sites.length) : "",
      chips: isOverview ? buildSummaryChips(view?.trends, status, view?.news) : [],
    },
    viewError: view == null,
    alert: alert ? { ...alert, siteName: activeName, retry: buildRetry(status, activeTab, collectPending) } : null,
    cards: buildCards(view?.cards, activeDays),
    trends: buildTrends(view?.trends),
    breakdowns: buildBreakdowns(view?.breakdowns),
    tables: buildTables(view?.tables),
    statusRows: buildStatusRows(status, isOverview ? null : activeTab, activeDays),
    news: isOverview ? buildNews(view?.news, dayOf(status?.generated_at)) : [],
    raw: buildRaw(view?.raw),
    settingsData: null,
  };
}

const WEEKDAYS = ["일", "월", "화", "수", "목", "금", "토"];
const CATEGORY_LABELS = { channel: "채널", sales: "판매" };

/**
 * 그림 띠 작은 줄: 분류 이름 · 수집 방식 (「채널 · 공식 API」「판매 · 화면 읽기」).
 * 분류가 「sales」가 아니면 채널로 본다.
 * @param {unknown} category site.json 의 category
 * @param {unknown} subtitle 서버 부제(「공식 API」 · 「화면 읽기」)
 * @returns {string} 화면 글자
 */
export function buildKicker(category, subtitle) {
  const label = CATEGORY_LABELS[category] ?? CATEGORY_LABELS.channel;
  return `${label} · ${String(subtitle ?? "")}`;
}

/**
 * 배너 위 날짜 줄. 「2026-12-10」 → 「12월 10일 목요일 · 7개 사이트」. 날짜가 아니면 「」.
 * @param {string | null} day 기준일 「YYYY-MM-DD」
 * @param {number} siteCount 등록된 사이트 수
 * @returns {string} 화면 글자
 */
export function formatTodayLine(day, siteCount) {
  const m = DAY_RE.exec(String(day ?? ""));
  if (!m) return "";
  const [year, month, date] = [Number(m[1]), Number(m[2]), Number(m[3])];
  const weekday = WEEKDAYS[new Date(Date.UTC(year, month - 1, date)).getUTCDay()];
  return `${month}월 ${date}일 ${weekday}요일 · ${siteCount}개 사이트`;
}

/**
 * 전체 요약 배너의 칩 3개 (이번 달 수입 · 오늘 수집 · 최근 소식). 값만 계산하고 그리기는 app.js 가 한다.
 * tone 은 ok · fail · neutral 이며 글과 함께 보인다(색만으로 구분하지 않음).
 * @param {unknown} trends 전체 요약의 trends (원본)
 * @param {object | null} status /api/status 응답
 * @param {unknown} news 전체 요약의 news 목록 (정규화 전이어도 개수만 센다)
 * @returns {{label: string, value: string, detail: string, tone: string}[]} 칩 3개
 */
export function buildSummaryChips(trends, status, news) {
  const normalized = buildTrends(trends);
  const bars = normalized.filter((t) => t.kind === "bars");
  const income = bars.find((t) => t.label === "월 수입 합계") ?? bars[0];
  const series = income?.current ?? [];
  const last = series.length ? series[series.length - 1][1] : null;
  const prev = series.length >= 2 ? series[series.length - 2][1] : null;
  let incomeDetail = "";
  let incomeTone = "neutral";
  // 마지막 막대가 아직 진행 중인 달(오늘이 속한 달)이면 한 달 전체와 견주는 % 는 오해를 준다 → 지난달 값만 보여 준다
  const lastMonth = series.length ? String(series[series.length - 1][0]) : "";
  const thisMonth = String(status?.generated_at ?? "").slice(0, 7);
  const inProgress = lastMonth !== "" && lastMonth === thisMonth;
  if (inProgress) {
    incomeDetail = `${Number(lastMonth.slice(5, 7))}월 진행 중${prev !== null ? ` · 지난달 ₩${fmtInt(prev)}` : ""}`;
  } else if (last !== null && prev !== null && prev !== 0) {
    const pct = ((last - prev) / Math.abs(prev)) * 100;
    if (last > prev) {
      incomeDetail = `↑ ${pct.toFixed(1)}%`;
      incomeTone = "ok";
    } else if (last < prev) {
      incomeDetail = `↓ ${Math.abs(pct).toFixed(1)}%`;
      incomeTone = "fail";
    } else {
      incomeDetail = "→ 0.0%";
    }
  }

  const sites = Array.isArray(status?.sites) ? status.sites : [];
  // 「오늘」은 서버가 응답을 만든 날(generated_at)로 본다 — 마지막 실행이 그날이 아니면 아직 안 모은 것
  const today = String(status?.generated_at ?? "").slice(0, 10);
  const ranToday = (s) => !today || String(s?.last_finished_at ?? "").slice(0, 10) === today;
  const problems = sites.filter((s) => s?.status !== "ok" || !ranToday(s));
  let collectDetail = "";
  let collectTone = "neutral";
  if (sites.length) {
    if (problems.length) {
      const first = problems[0];
      const more = problems.length > 1 ? ` 외 ${problems.length - 1}곳` : "";
      const label = ranToday(first) ? statusInfo(first.status).label : "오늘 아직 안 모음";
      collectDetail = `${String(first.name ?? first.id)} ${label}${more}`;
      collectTone = "fail";
    } else {
      collectDetail = "모두 정상";
      collectTone = "ok";
    }
  }

  const newsCount = Array.isArray(news) ? news.length : 0;
  return [
    {
      label: "이번 달 수입",
      value: last === null ? "-" : `₩${fmtInt(last)}`,
      detail: incomeDetail,
      tone: incomeTone,
    },
    {
      label: "오늘 수집",
      value: sites.length ? `${sites.length - problems.length} / ${sites.length}` : "-",
      detail: collectDetail,
      tone: collectTone,
    },
    {
      label: "최근 소식",
      value: newsCount ? `${newsCount}건` : "없음",
      detail: "",
      tone: "neutral",
    },
  ];
}
