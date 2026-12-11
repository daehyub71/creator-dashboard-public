// 인스타 최근 게시물 N개의 인사이트 화면을 연다 (SPEC D4 · D5-2, T2-3).
// collect.mjs 가 표준 쪽(profile) 뒤에 부른다. 게시물 → 「인사이트 보기」 → /insights/media/<번호>/.
// 본문은 출력하지 않고 파일로만 남긴다. 게시물 하나가 실패해도 다음 게시물로 넘어간다.
const path = await import("node:path");

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const short = (err) => String(err?.message ?? err).split("\n")[0].slice(0, 200);

export async function run({ page, job, save }) {
  const limit = Number(job.options?.recent_posts ?? 10);
  const handle = String(job.options?.handle ?? "");
  await page.goto(`https://www.instagram.com/${handle}/`, { timeout: 45000 });
  await page.waitForTimeout(4000);
  // 프로필 격자의 앞에서부터 — 고정 게시물이 있으면 그것도 앞에 온다(화면 순서 그대로)
  const links = await page.evaluate((n) => {
    const hrefs = [...document.querySelectorAll('a[href*="/p/"], a[href*="/reel/"]')]
      .map((a) => a.getAttribute("href"))
      .filter(Boolean);
    return [...new Set(hrefs)].slice(0, n);
  }, limit);

  const results = [];
  const index = [];
  for (let i = 0; i < links.length; i += 1) {
    const id = `post_${String(i + 1).padStart(2, "0")}`;
    const started = Date.now();
    const result = { id, status: "ok", final_url: "", files: {}, error: "", ms: 0 };
    try {
      await page.goto(`https://www.instagram.com${links[i]}`, { timeout: 45000 });
      await page.waitForTimeout(3000);
      result.files.text = await save(`${id}.txt`, await page.evaluate(() => document.body.innerText));
      await page.click("text=인사이트 보기", { label: "open post insights" });
      await page.waitForTimeout(4500);
      result.final_url = await page.url();
      if (!result.final_url.includes("/insights/")) throw new Error("인사이트 화면이 열리지 않음");
      result.files.insights = await save(
        `${id}_insights.txt`,
        await page.evaluate(() => document.body.innerText),
      );
      result.files.insights_snapshot = await save(
        `${id}_insights.snap.txt`,
        await page.snapshot({ scope: "full_page" }),
      );
      const shot = `${id}_insights.png`;
      await page.screenshot({ path: path.join(job.out_dir, shot) });
      result.files.screenshot = shot;
    } catch (err) {
      result.status = "error";
      result.error = short(err);
    }
    result.ms = Date.now() - started;
    results.push(result);
    index.push({ id, href: links[i], insights_url: result.final_url, status: result.status });
    await sleep(Number(job.gap_ms ?? 1500));
  }
  await save("posts.json", JSON.stringify(index, null, 2));
  return results;
}
