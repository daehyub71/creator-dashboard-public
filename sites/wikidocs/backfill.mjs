// 위키독스 과거 채우기 — 책 통계 쪽에서 기간 버튼「90일」을 눌러 일별 차트를 길게 모은다.
// 평소 쪽의 기간(30일 안팎) 밖 날짜를 채운다. collect.mjs 가 평소 쪽 뒤에 run({page, job, save}) 로 부른다.
// 결과: <쪽id>_d90.txt (본문 글자 · 기간 줄) 와 <쪽id>_d90.chart.json (Chart.js 라벨 · 값).
import { chartKey, fileName, normalizeCharts, pacingMs, readChartsInPage, shortError } from "../../browser/lib.mjs";

export const WINDOW_BUTTON = "text=90일";
export const WINDOW_LABEL = "90일 기간 버튼";
const CHART_WAIT_TRIES = 10; // 버튼을 누른 뒤 차트가 바뀔 때까지 기다리는 최대 초
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const pause = () => sleep(pacingMs(Math.random()));

/**
 * 과거 채우기 쪽 id: 「<쪽id>_d90」.
 * @param {string} pageId 책 쪽 id(예: book_<책 번호>).
 * @returns {string} 과거 쪽 id.
 */
export function backfillPageId(pageId) {
  return `${pageId}_d90`;
}

/**
 * 과거 채우기 실행. 책 쪽마다 직접 주소로 열고 「90일」을 눌러 차트가 바뀌면 글자와 차트를 남긴다.
 * @param {{page: any, job: any, save: (name: string, content: string) => Promise<string>}} ctx 실행 문맥.
 * @returns {Promise<object[]>} 과거 쪽 결과 목록.
 */
export async function run({ page, job, save }) {
  const out = [];
  for (const spec of job.pages) {
    const started = Date.now();
    const id = backfillPageId(spec.id);
    try {
      await page.goto(spec.url, { timeout: 45000 });
      await page.waitForTimeout(spec.wait_ms);
      const before = chartKey(normalizeCharts(await page.evaluate(readChartsInPage)));
      await page.click(WINDOW_BUTTON, { label: WINDOW_LABEL });
      let charts = [];
      let changed = false;
      for (let t = 0; t < CHART_WAIT_TRIES && !changed; t += 1) {
        await sleep(1000);
        charts = normalizeCharts(await page.evaluate(readChartsInPage));
        changed = chartKey(charts) !== before;
      }
      if (!changed) throw new Error("기간 버튼 뒤 차트가 안 바뀜");
      const text = await page.evaluate(() => document.body.innerText);
      const textFile = await save(fileName(id, "text"), text);
      const chartFile = await save(fileName(id, "chart"), JSON.stringify(charts));
      out.push({
        id,
        status: "ok",
        final_url: await page.url(),
        files: { text: textFile, chart: chartFile },
        error: "",
        ms: Date.now() - started,
      });
    } catch (err) {
      out.push({ id, status: "error", final_url: "", files: {}, error: shortError(err), ms: Date.now() - started });
    }
    await pause();
  }
  return out;
}
