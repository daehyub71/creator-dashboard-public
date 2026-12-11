// 쪽 목록을 ego lite 브라우저로 모은다 (SPEC F2 · N3 · N4). 작업 파일 경로는 collector/ego.py 가 채운다.
// 로그인 화면이면 우회하지 않고 그 쪽에서 멈춘다. 결과는 job.out 에 JSON 으로 적고, 본문은 출력하지 않는다.
const fs = await import("node:fs/promises");
const path = await import("node:path");
const { pathToFileURL } = await import("node:url");
const job = JSON.parse(await fs.readFile(__JOB__, "utf8"));
const lib = await import(pathToFileURL(job.lib).href);
const { isLoginUrl, fileName, downloadName, safeName, shortError, readChartsInPage, normalizeCharts } = lib;
const { attemptLoginOnce } = await import(pathToFileURL(job.login_module).href);

const done = [];
let timer;
let task;
let loginAttempt = null; // 이 실행의 자동 로그인 결과 — 시도하지 않았으면 null (SPEC D11)

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/** 공통 저장 함수 — 사이트 고유 스크립트(custom)가 파일을 남길 때 쓴다. */
async function saveFile(name, content) {
  const file = safeName(name);
  await fs.writeFile(path.join(job.out_dir, file), String(content), "utf8");
  return file;
}

/** 쪽 하나를 연다. 오류는 이 쪽의 status 로만 남기고 다음 쪽으로 넘어간다. */
async function runPage(page, spec) {
  const started = Date.now();
  const result = { id: spec.id, status: "ok", final_url: "", files: {}, error: "", ms: 0 };
  try {
    await page.goto(spec.url, { timeout: 45000 });
    if (spec.wait_for) {
      try {
        await page.waitForSelector(spec.wait_for, { timeout: 15000 });
      } catch {
        // 선택자를 못 찾아도 치명적이지 않다 — wait_ms 만큼 더 기다리고 진행한다
      }
    }
    await page.waitForTimeout(spec.wait_ms);
    result.final_url = await page.url();
    if (isLoginUrl(result.final_url, job.login_signs)) {
      result.status = "login";
    } else {
      for (const kind of spec.capture) {
        const name = fileName(spec.id, kind);
        const target = path.join(job.out_dir, name);
        if (kind === "text") {
          const text = await page.evaluate(() => document.body.innerText);
          await fs.writeFile(target, String(text), "utf8");
        } else if (kind === "snapshot") {
          const snap = await page.snapshot({ scope: "full_page" });
          await fs.writeFile(target, String(snap), "utf8");
        } else if (kind === "screenshot") {
          await page.screenshot({ path: target });
        } else if (kind === "chart") {
          // Chart.js 차트 데이터(라벨 · 값)를 JSON 으로 남긴다. Chart 가 없으면 [] (글자 · 그림은 건드리지 않는다)
          const charts = normalizeCharts(await page.evaluate(readChartsInPage));
          await fs.writeFile(target, JSON.stringify(charts), "utf8");
        }
        result.files[kind] = name;
      }
      if (spec.download) {
        const waiter = page.waitForEvent("download", { timeout: spec.download.timeout_ms });
        await page.click(spec.download.click);
        const download = await waiter;
        const name = downloadName(spec.id, download.suggestedFilename());
        await download.saveAs(path.join(job.out_dir, name));
        result.files.download = name;
      }
    }
  } catch (err) {
    result.status = "error";
    result.error = shortError(err);
  }
  result.ms = Date.now() - started;
  return result;
}

/** 표준 쪽 → 사이트 고유 스크립트 순서로 모은다. 결과는 done 에 쌓는다. */
async function run() {
  const page = (await task.pages())[0] ?? (await task.newPage());
  const gate = { tried: false }; // 실행 한 번에 자동 로그인은 한 번만
  let loggedOut = false;
  for (let i = 0; i < job.pages.length; i += 1) {
    if (i > 0) await sleep(job.gap_ms);
    let result = await runPage(page, job.pages[i]);
    if (result.status === "login" && job.login?.method && job.login.method !== "none") {
      const attempt = await attemptLoginOnce(gate, page, job.login);
      if (attempt) {
        loginAttempt = attempt;
        if (attempt.status === "ok") {
          // 로그인 성공 뒤 같은 쪽을 한 번 더 연다(사람 속도로 잠깐 쉰다)
          await sleep(job.gap_ms);
          result = await runPage(page, job.pages[i]);
        }
      }
    }
    done.push(result);
    if (result.status === "login") {
      loggedOut = true;
      break;
    }
  }
  // 로그인 화면에서 멈췄으면 사이트 고유 스크립트도 돌리지 않는다
  if (job.custom && !loggedOut) {
    try {
      const mod = await import(pathToFileURL(job.custom).href);
      const extra = await mod.run({ task, page, job, save: saveFile });
      if (Array.isArray(extra)) done.push(...extra);
    } catch (err) {
      done.push({ id: "custom", status: "error", final_url: "", files: {}, error: shortError(err), ms: 0 });
    }
  }
  // 과거 채우기: 평소 쪽 · 사이트 고유 스크립트 뒤에 기간을 길게 모은다. 실패해도 평소 결과는 남는다.
  if (job.backfill_script && job.backfill && !loggedOut) {
    try {
      const mod = await import(pathToFileURL(job.backfill_script).href);
      const extra = await mod.run({ task, page, job, save: saveFile });
      if (Array.isArray(extra)) done.push(...extra);
    } catch (err) {
      done.push({ id: "backfill", status: "error", final_url: "", files: {}, error: shortError(err), ms: 0 });
    }
  }
}

try {
  await fs.mkdir(job.out_dir, { recursive: true });
  task = await taskSpace(job.space);
  const limit = new Promise((resolve) => {
    timer = setTimeout(() => resolve({ error: "제한 시간" }), job.limit_ms);
  });
  // 제한 시간이 지나도 run 은 계속 돌 수 있으므로 뒤의 오류는 버린다
  const outcome = await Promise.race([
    run().then(() => ({}), (err) => ({ error: shortError(err) })),
    limit,
  ]);
  await fs.writeFile(
    job.out,
    JSON.stringify({ ...outcome, pages: done, login_attempt: loginAttempt }),
    "utf8",
  );
} catch (err) {
  await fs.writeFile(
    job.out,
    JSON.stringify({ error: shortError(err), pages: done, login_attempt: loginAttempt }),
    "utf8",
  );
} finally {
  clearTimeout(timer);
  if (task) {
    try {
      await task.finish({ keep: [] });
    } catch {
      // 작업 공간 닫기 실패는 결과 파일에 영향을 주지 않는다
    }
  }
}
