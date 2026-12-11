// 네이버 블로그 과거 채우기 — 방문 · 방문 횟수 · 순방문 표를 달력으로 기준일을 옮겨 거슬러 읽는다 (F9).
// 한 화면은 기준일부터 15일이다. 「이전 기간 조회」는 하루씩만 움직여서(12-10 실측) 쓰지 않고,
// 달력(react-datepicker)에서 기준일을 15일씩 앞으로 골라 본문 글자를 <쪽id>_prevNN.txt 로 남긴다.
// collect.mjs 가 평소 쪽 뒤에 run({page, job, save}) 로 부른다.
import { pacingMs, shortError } from "../../browser/lib.mjs";

export const PERIOD_DAYS = 15; // 표 한 화면이 보여 주는 날짜 수
export const BACKFILL_TABLE_PAGES = ["visit_pv", "visit", "uv"];
const CALENDAR_BUTTON = "button.u_ni_btn_calendar";
const MAX_MONTH_STEPS = 13;
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const pause = () => sleep(pacingMs(Math.random()));

/**
 * 과거 채우기에서 고를 기준일 수. 첫 화면(15일)을 뺀 나머지 기간을 덮는다.
 * @param {number} days 거슬러 볼 일수.
 * @returns {number} 기준일 수.
 */
export function prevPresses(days) {
  return Math.max(0, Math.ceil(days / PERIOD_DAYS) - 1);
}

/**
 * 과거 쪽 id: 「<쪽id>_prevNN」 (NN 은 두 자리).
 * @param {string} pageId 표 쪽 id.
 * @param {number} n 순서(1부터).
 * @returns {string} 과거 쪽 id.
 */
export function prevPageId(pageId, n) {
  return `${pageId}_prev${String(n).padStart(2, "0")}`;
}

/**
 * 화면 글자의 「YYYY.MM.DD. 기준」 에서 기준일을 읽는다.
 * @param {string} text 본문 글자.
 * @returns {string|null} YYYY-MM-DD 또는 null.
 */
export function shownAnchor(text) {
  const m = /(\d{4})\.(\d{2})\.(\d{2})\.\s*기준/.exec(String(text));
  return m ? `${m[1]}-${m[2]}-${m[3]}` : null;
}

/**
 * 기준일에서 15일씩 앞으로 간 날짜 n 개.
 * @param {string} anchor YYYY-MM-DD.
 * @param {number} count 개수.
 * @returns {string[]} YYYY-MM-DD 목록(가까운 것부터).
 */
export function targetAnchors(anchor, count) {
  const base = new Date(`${anchor}T00:00:00Z`);
  const out = [];
  for (let k = 1; k <= count; k += 1) {
    const d = new Date(base.getTime() - k * PERIOD_DAYS * 86400000);
    out.push(d.toISOString().slice(0, 10));
  }
  return out;
}

/**
 * 달력 머리(「이전 달 / 12 / 2026 / …」)에서 보이는 연 · 월을 읽는다.
 * @param {string} text 머리 글자.
 * @returns {{year: number, month: number}|null} 연 · 월.
 */
export function parseCalendarHead(text) {
  const nums = String(text).match(/\d+/g) ?? [];
  const month = nums.map(Number).find((n) => n >= 1 && n <= 12);
  const year = nums.map(Number).find((n) => n >= 2000);
  return month && year ? { year, month } : null;
}

/**
 * 보이는 달에서 목표 달까지 「이전 달」 을 누를 횟수(음수면 0).
 * @param {{year: number, month: number}} shown 보이는 달.
 * @param {string} target YYYY-MM-DD.
 * @returns {number} 누를 횟수.
 */
export function monthSteps(shown, target) {
  const [y, m] = target.split("-").map(Number);
  return Math.max(0, (shown.year - y) * 12 + (shown.month - m));
}

/**
 * 과거 채우기 실행. 표 쪽마다 직접 주소로 열고 달력에서 기준일을 골라 읽는다.
 * @param {{page: any, job: any, save: (name: string, content: string) => Promise<string>}} ctx 실행 문맥.
 * @returns {Promise<object[]>} 과거 쪽 결과 목록.
 */
export async function run({ page, job, save }) {
  const count = prevPresses(job.backfill.days);
  const out = [];
  for (const pageId of BACKFILL_TABLE_PAGES) {
    const spec = job.pages.find((item) => item.id === pageId);
    if (!spec) continue;
    try {
      await page.goto(spec.url, { timeout: 45000 });
      await page.waitForTimeout(spec.wait_ms);
      const anchor = shownAnchor(await page.evaluate(() => document.body.innerText));
      if (!anchor) throw new Error("기준일을 못 읽음");
      const targets = targetAnchors(anchor, count);
      for (let n = 1; n <= targets.length; n += 1) {
        const target = targets[n - 1];
        const id = prevPageId(pageId, n);
        const started = Date.now();
        try {
          await page.click(CALENDAR_BUTTON, { label: "open calendar" });
          await page.waitForTimeout(1200);
          const head = await page.evaluate(
            () => document.querySelector(".u_ni_calendar_component [class*=header]")?.innerText ?? "",
          );
          const shown = parseCalendarHead(head);
          if (!shown) throw new Error("달력 머리를 못 읽음");
          const steps = Math.min(monthSteps(shown, target), MAX_MONTH_STEPS);
          for (let s = 0; s < steps; s += 1) {
            await page.click("a.react-datepicker__navigation--previous", { label: "previous month" });
            await page.waitForTimeout(500);
          }
          const day = Number(target.slice(8, 10));
          const clicked = await page.evaluate((d) => {
            const cells = [...document.querySelectorAll(".u_ni_calendar_component td.react-datepicker__day")]
              .filter((td) => !/outside-month|disabled/.test(td.className) && td.innerText.trim() === String(d));
            if (cells.length !== 1) return cells.length;
            (cells[0].querySelector("a") ?? cells[0]).click();
            return 1;
          }, day);
          if (clicked !== 1) throw new Error(`날짜 칸 ${clicked}개`);
          await page.waitForTimeout(2500);
          const text = await page.evaluate(() => document.body.innerText);
          if (shownAnchor(text) !== target) throw new Error(`기준일이 ${target} 로 안 바뀜`);
          const file = await save(`${id}.txt`, text);
          out.push({ id, status: "ok", final_url: await page.url(), files: { text: file }, error: "", ms: Date.now() - started });
        } catch (err) {
          out.push({ id, status: "error", final_url: "", files: {}, error: shortError(err), ms: Date.now() - started });
          break;
        }
        await pause();
      }
    } catch (err) {
      out.push({ id: `${pageId}_prev_error`, status: "error", final_url: "", files: {}, error: shortError(err), ms: 0 });
    }
  }
  return out;
}
