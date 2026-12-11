// 애드포스트 과거 채우기 — 수입 보고서의 시작 날짜를 과거로 옮겨 CSV 를 한 번 더 받는다 (SPEC 과거 채우기).
// collect.mjs 가 평소 쪽(revenue) 뒤에 run({page, job, save}) 로 부른다. 결과 쪽 id 는 revenue_backfill.
import { pacingMs, safeName, shortError } from "../../browser/lib.mjs";
const path = await import("node:path");

export const MAX_DAILY_DAYS = 90; // 일간 보고서가 받는 최대 기간
export const BACKFILL_PAGE_ID = "revenue_backfill";
const DAY_MS = 86400000;
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const pause = () => sleep(pacingMs(Math.random()));
const pad = (n) => String(n).padStart(2, "0");

/**
 * 「YYYY-MM-DD」 를 UTC 밀리초로.
 * @param {string} iso 날짜 문자열.
 * @returns {number} UTC 밀리초.
 */
function toUtc(iso) {
  const [y, m, d] = iso.split("-").map(Number);
  return Date.UTC(y, m - 1, d);
}

/**
 * UTC 밀리초를 「YYYY-MM-DD」 로.
 * @param {number} ms UTC 밀리초.
 * @returns {string} 날짜 문자열.
 */
function toIso(ms) {
  const d = new Date(ms);
  return `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())}`;
}

/**
 * 과거 채우기 시작일: 관측일의 어제에서 (days-1)일 전. 일간 보고서는 90일까지만 받는다.
 * @param {string} obsDate 관측일(YYYY-MM-DD).
 * @param {number} days 거슬러 볼 일수.
 * @returns {string} 시작일(YYYY-MM-DD).
 */
export function backfillStartDate(obsDate, days) {
  const span = Math.min(days, MAX_DAILY_DAYS) - 1;
  return toIso(toUtc(obsDate) - DAY_MS - span * DAY_MS);
}

/**
 * 달력 칸의 title 글자. 앞 0 없이 쓴다(「2026년 9월 11일」).
 * @param {string} iso 날짜(YYYY-MM-DD).
 * @returns {string} 달력 칸 title.
 */
export function calendarTitle(iso) {
  const [y, m, d] = iso.split("-").map(Number);
  return `${y}년 ${m}월 ${d}일`;
}

/**
 * 달력 머리의 년 · 월 글자로 현재 보이는 달을 읽는다.
 * @param {string} yearText 「2026년」.
 * @param {string} monthText 「12월」.
 * @returns {{year: number, month: number}} 보이는 달.
 */
export function parseYearMonth(yearText, monthText) {
  const y = /(\d{4})/.exec(yearText);
  const m = /(\d{1,2})/.exec(monthText);
  if (!y || !m) throw new Error("달력 년월을 읽을 수 없음");
  return { year: Number(y[1]), month: Number(m[1]) };
}

/**
 * 날짜 문자열이 속한 달.
 * @param {string} iso 날짜(YYYY-MM-DD).
 * @returns {{year: number, month: number}} 달.
 */
export function yearMonthOf(iso) {
  const [y, m] = iso.split("-").map(Number);
  return { year: y, month: m };
}

/**
 * 보이는 달에서 목표 달까지 「이전 달」 버튼을 누를 횟수. 최대 4번, 앞으로는 0번.
 * @param {{year: number, month: number}} shown 보이는 달.
 * @param {{year: number, month: number}} target 목표 달.
 * @returns {number} 누를 횟수.
 */
export function prevMonthClicks(shown, target) {
  const gap = (shown.year - target.year) * 12 + (shown.month - target.month);
  return Math.min(4, Math.max(0, gap));
}

/**
 * 내려받은 CSV 저장 이름: `revenue_backfill` + 원래 확장자(안전한 글자만).
 * @param {string} suggested 브라우저가 제안한 파일 이름.
 * @returns {string} 저장 파일 이름.
 */
export function adpostBackfillName(suggested) {
  const ext = /\.[A-Za-z0-9]{1,8}$/.exec(String(suggested))?.[0] ?? "";
  return safeName(`${BACKFILL_PAGE_ID}${ext}`);
}

/**
 * 과거 채우기 실행. 기간 시작일을 달력에서 고르고 조회 · 다운로드한다.
 * @param {{page: any, job: any, save: (name: string, content: string) => Promise<string>}} ctx 실행 문맥.
 * @returns {Promise<object[]>} 쪽 결과 목록(한 줄).
 */
export async function run({ page, job, save }) {
  const spec = job.pages.find((item) => item.id === "revenue");
  const result = { id: BACKFILL_PAGE_ID, status: "ok", final_url: "", files: {}, error: "", ms: 0 };
  const started = Date.now();
  try {
    await page.goto(spec.url, { timeout: 45000 });
    await page.waitForTimeout(spec.wait_ms);
    await page.click("a.btn-date >> nth=0");
    await page.waitForSelector(".rc-calendar", { timeout: 10000 });
    await pause();
    const shownText = await page.evaluate(() => ({
      year: document.querySelector(".rc-calendar-year-select")?.innerText ?? "",
      month: document.querySelector(".rc-calendar-month-select")?.innerText ?? "",
    }));
    const start = backfillStartDate(job.backfill.obs_date, job.backfill.days);
    const clicks = prevMonthClicks(
      parseYearMonth(shownText.year, shownText.month),
      yearMonthOf(start),
    );
    for (let i = 0; i < clicks; i += 1) {
      await page.click(".rc-calendar-prev-month-btn");
      await pause();
    }
    await page.click(`td[title="${calendarTitle(start)}"]`);
    await pause();
    await page.click("text=조회하기");
    await page.waitForTimeout(3000);
    const waiter = page.waitForEvent("download", { timeout: spec.download.timeout_ms });
    await page.click(spec.download.click);
    const download = await waiter;
    const csv = adpostBackfillName(download.suggestedFilename());
    await download.saveAs(path.join(job.out_dir, csv));
    result.files.download = csv;
    result.files.text = await save(
      `${BACKFILL_PAGE_ID}.txt`,
      await page.evaluate(() => document.body.innerText),
    );
    result.final_url = await page.url();
  } catch (err) {
    result.status = "error";
    result.error = shortError(err);
  }
  result.ms = Date.now() - started;
  return [result];
}
