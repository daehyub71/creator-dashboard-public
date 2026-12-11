// 작가와 과거 채우기 — 판매 표 두 개의 연도 버튼을 하나씩 눌러 그 해 표를 남긴다 (SPEC 과거 채우기).
// 연도 버튼은 표마다 5개(2022~2026)라 화면 순서 10개 중 지금 고른 연도를 뺀 나머지를 누른다.
// 표 번호: 1 = 월별 판매액 및 정산액, 2 = 월별 판매 및 대여 건수. 날짜 일수(days)는 쓰지 않는다.
import { pacingMs, shortError } from "../../browser/lib.mjs";

const YEAR_TEXT = /^20(2[2-6])$/;
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const pause = () => sleep(pacingMs(Math.random()));

/**
 * 연도 버튼 하나가 지금 고른 상태인지. 클래스에 active · selected, 또는 aria-pressed 가 true 면 그렇다.
 * @param {string} className 버튼 class 글자.
 * @param {string | null} pressed aria-pressed 값.
 * @returns {boolean} 고른 상태면 true.
 */
export function isActiveButton(className, pressed) {
  return /\bactive\b|\bselected\b/.test(String(className ?? "")) || pressed === "true";
}

/**
 * 화면 순서의 버튼 목록에서 누를 연도 버튼을 고른다. 연도 글자가 아닌 버튼은 셈에 넣지 않는다.
 * @param {{text: string, className: string, pressed: string | null}[]} buttons 화면 순서 버튼.
 * @returns {{index: number, table: number, year: string}[]} index 는 연도 버튼끼리의 순서.
 */
export function pickYearButtons(buttons) {
  const years = buttons.filter((button) => YEAR_TEXT.test(button.text.trim()));
  const half = years.length / 2;
  const picked = [];
  years.forEach((button, index) => {
    if (isActiveButton(button.className, button.pressed)) return;
    picked.push({
      index,
      table: index < half ? 1 : 2,
      year: button.text.trim(),
    });
  });
  return picked;
}

/**
 * 표 번호 · 연도로 누를 버튼 선택자. 두 표에 같은 연도 글자가 있어 화면 순서(nth)로 고른다.
 * @param {number} table 표 번호(1 또는 2).
 * @param {string} year 연도 글자.
 * @returns {string} ego 선택자.
 */
export function yearSelector(table, year) {
  return `text="${year}" >> nth=${table - 1}`;
}

/**
 * 화면 글자에 그 해의 월 표기(YYMM)가 하나라도 있는지.
 * @param {string} text 본문 글자.
 * @param {string} year 연도 글자.
 * @returns {boolean} 바뀌었으면 true.
 */
export function showsYear(text, year) {
  const yy = String(year).slice(2);
  return new RegExp(`\\b${yy}(0[1-9]|1[0-2])\\b`).test(String(text));
}

/**
 * 과거 연도 표의 저장 파일 이름: monthly_<표번호>_<연도>.txt 또는 .snap.txt.
 * @param {number} table 표 번호(1 또는 2).
 * @param {string} year 연도 글자(2022~2026).
 * @param {"text" | "snapshot"} kind 저장 종류.
 * @returns {string} 파일 이름.
 */
export function backfillFileName(table, year, kind) {
  const suffix = kind === "snapshot" ? ".snap.txt" : ".txt";
  return `monthly_${table}_${year}${suffix}`;
}

/**
 * 과거 채우기 실행. 연도 버튼을 하나씩 누르고 본문 글자와 스냅샷(표 읽기용)을 남긴다.
 * @param {{page: any, job: any, save: (name: string, content: string) => Promise<string>}} ctx 실행 문맥.
 * @returns {Promise<object[]>} 과거 쪽 결과 목록.
 */
export async function run({ page, job, save }) {
  const spec = job.pages.find((item) => item.id === "monthly");
  await page.goto(spec.url, { timeout: 45000 });
  await page.waitForTimeout(spec.wait_ms);
  const buttons = await page.evaluate(() =>
    [...document.querySelectorAll("button")].map((button) => ({
      text: (button.innerText || "").trim(),
      className: String(button.className || ""),
      // 실제 화면은 aria-selected 로 선택 연도를 표시한다(12-10 실측)
      pressed: button.getAttribute("aria-selected") ?? button.getAttribute("aria-pressed"),
    })),
  );
  const out = [];
  for (const target of pickYearButtons(buttons)) {
    const id = `monthly_${target.table}_${target.year}`;
    const started = Date.now();
    const result = { id, status: "ok", final_url: "", files: {}, error: "", ms: 0 };
    try {
      // DOM 의 click() 으로는 표가 안 바뀐다(12-10 실측) — ego 의 실제 클릭으로 누른다
      await page.click(yearSelector(target.table, target.year), { label: `year ${target.year} tab` });
      await page.waitForTimeout(3000);
      const shown = await page.evaluate(() => document.body.innerText);
      if (!showsYear(shown, target.year)) throw new Error(`${target.year} 표로 안 바뀜`);
      result.files.text = await save(
        backfillFileName(target.table, target.year, "text"),
        await page.evaluate(() => document.body.innerText),
      );
      result.files.snapshot = await save(
        backfillFileName(target.table, target.year, "snapshot"),
        await page.snapshot({ scope: "full_page" }),
      );
      result.final_url = await page.url();
    } catch (err) {
      result.status = "error";
      result.error = shortError(err);
    }
    result.ms = Date.now() - started;
    out.push(result);
    await pause();
  }
  return out;
}
