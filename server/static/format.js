// 화면 문자열 처리 · 상태 표 · 주소 해시 상태. DOM 없이 시험되는 순수 함수만 둔다.

export const DAY_CHOICES = [7, 30, 90];
export const DEFAULT_DAYS = 30;
export const OVERVIEW_TAB = "overview";
// 지표 설정 화면 (탭 줄에는 없고 왼쪽 메뉴에서만 고른다)
export const SETTINGS_TAB = "settings";

const ESCAPES = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };

/**
 * 서버에서 온 문자열을 HTML 에 안전하게 넣도록 이스케이프한다.
 * @param {unknown} value 사이트에서 온 글(제목 · 메시지 · 라벨 등)
 * @returns {string} 이스케이프된 문자열
 */
export function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => ESCAPES[ch]);
}

/**
 * 정수를 천 단위 쉼표 문자열로 만든다. 숫자가 아니면 「-」.
 * @param {unknown} value 숫자
 * @returns {string} 예: 48210 → "48,210"
 */
export function fmtInt(value) {
  const n = Math.round(Number(value));
  if (!Number.isFinite(n)) return "-";
  return String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ",");
}

/**
 * 수집 상태 코드 → 글 · 아이콘 · 색 등급. 색만으로 구분하지 않도록 글과 아이콘을 함께 준다.
 * tone 은 CSS 클래스 tone-ok · tone-warn · tone-fail · tone-neutral 에 대응한다.
 */
const STATUS_TABLE = {
  ok: { label: "정상", icon: "check", tone: "ok" },
  partial: { label: "일부만", icon: "alert", tone: "warn" },
  login_required: { label: "로그인 필요", icon: "lock", tone: "fail" },
  layout_changed: { label: "화면 바뀜", icon: "alert", tone: "fail" },
  timeout: { label: "시간 초과", icon: "clock", tone: "fail" },
  browser_down: { label: "브라우저 꺼짐", icon: "power", tone: "fail" },
  error: { label: "오류", icon: "x", tone: "fail" },
};

/**
 * 상태 코드의 글 · 아이콘 · 등급을 돌려준다. 모르는 코드는 「알 수 없음」.
 * @param {unknown} status 서버의 status 값
 * @returns {{key: string, label: string, icon: string, tone: string}} 표시용 정보
 */
export function statusInfo(status) {
  const key = String(status ?? "");
  if (Object.prototype.hasOwnProperty.call(STATUS_TABLE, key)) {
    return { key, ...STATUS_TABLE[key] };
  }
  return { key, label: "알 수 없음", icon: "question", tone: "neutral" };
}

/**
 * 문제가 있는 사이트인지 (정상이 아니면 문제).
 * @param {unknown} status 서버의 status 값
 * @returns {boolean} 문제가 있으면 true
 */
export function isProblem(status) {
  return String(status ?? "") !== "ok";
}

/**
 * 주소 해시(#tab=…&days=…)를 읽는다. 모르는 탭은 전체 요약, 기간은 7·30·90 외에는 30.
 * @param {string} hash location.hash 값
 * @param {string[]} tabIds 화면에 있는 탭 id 목록 (전체 요약 포함)
 * @returns {{tab: string, days: number}} 현재 상태
 */
export function parseHash(hash, tabIds) {
  const params = new URLSearchParams(String(hash ?? "").replace(/^#/, ""));
  const requested = params.get("tab");
  const tab = requested && tabIds.includes(requested) ? requested : OVERVIEW_TAB;
  const days = Number(params.get("days"));
  return { tab, days: DAY_CHOICES.includes(days) ? days : DEFAULT_DAYS };
}

/**
 * 해시가 지표 설정 화면인지 본다 (#tab=settings).
 * @param {string} hash location.hash 값
 * @returns {boolean} 지표 설정이면 true
 */
export function isSettingsHash(hash) {
  return new URLSearchParams(String(hash ?? "").replace(/^#/, "")).get("tab") === SETTINGS_TAB;
}

/**
 * 상태를 주소 해시로 만든다.
 * @param {{tab: string, days: number}} state 탭 id 와 기간
 * @returns {string} 예: "#tab=youtube&days=30"
 */
export function buildHash({ tab, days }) {
  return `#tab=${encodeURIComponent(tab)}&days=${days}`;
}

/**
 * 「2026-12-10T10:34:51」 → 「2026-12-10 10:34」.
 * @param {unknown} iso 날짜 시각 문자열
 * @returns {string} 짧은 날짜 시각, 없으면 빈 문자열
 */
export function fmtDateTime(iso) {
  const text = String(iso ?? "");
  const m = /^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})/.exec(text);
  if (m) return `${m[1]} ${m[2]}`;
  return text;
}

/**
 * 「2026-12-08」 → 「12-08」. 다른 모양이면 그대로.
 * @param {unknown} day 날짜 문자열
 * @returns {string} 짧은 날짜
 */
export function fmtShortDate(day) {
  const text = String(day ?? "");
  const m = /^\d{4}-(\d{2}-\d{2})$/.exec(text);
  return m ? m[1] : text;
}

/**
 * 원본 파일 링크를 쓸 수 있는지 본다. 같은 서버의 /raw/ 아래 상대 경로만 허용한다.
 * @param {unknown} url 서버가 준 주소
 * @returns {string | null} 쓸 수 있으면 그 주소, 아니면 null
 */
export function safeRawUrl(url) {
  const text = String(url ?? "");
  if (!text.startsWith("/raw/") || text.includes("..") || /[\s\\]/.test(text)) return null;
  return text;
}
