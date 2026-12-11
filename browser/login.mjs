// 자동 로그인 한 번 (SPEC D2 · D11 · F6). ego-browser API 는 collect.mjs 가 쓰는 것만 쓴다(page.click · page.evaluate · page.url · page.waitForTimeout).
// 우회하지 않는다: 2단계 인증 · 캡차 표식이 보이면 아무것도 더 누르지 않고 human_check 로 돌아간다.

/** 사람이 확인해야 하는 화면을 알리는 표식(소문자 비교). 이 목록은 이 파일에서만 고친다. */
export const HUMAN_CHECK_SIGNS = Object.freeze([
  "2단계",
  "2-Step",
  "인증 코드",
  "보안 문자",
  "captcha",
  "recaptcha",
  "/challenge/",
]);

const STEP_WAIT_MS = 2000; // 단계 사이 사람 속도 대기
const REDIRECT_WAIT_MS = 5000; // 네이버 로그인 뒤 원래 쪽으로 돌아오기를 기다리는 시간
const GOOGLE_HOST = "accounts.google.com";
const NAVER_LOGIN_HOST = "nid.naver.com";
const PASSWORD_FIELD = 'input[type="password"]';
const GOOGLE_NEXT = "loc=role:button[name='다음']"; // 비밀번호 화면의 다음 버튼 (실측 후 확정)

/**
 * 본문 · 주소에 사람 확인 표식이 있는지 본다.
 * @param {string} text 쪽 본문 글자.
 * @param {string} url 쪽 주소.
 * @returns {boolean} 표식 중 하나라도 있으면 true.
 */
export function hasHumanCheck(text, url) {
  const haystack = `${url}\n${text}`.toLowerCase();
  return HUMAN_CHECK_SIGNS.some((sign) => haystack.includes(sign.toLowerCase()));
}

/** 현재 쪽에 사람 확인 화면이 떴는지 본다. */
async function checkHuman(page) {
  const url = String(await page.url());
  const text = await page.evaluate(() => document.body.innerText);
  return hasHumanCheck(String(text ?? ""), url);
}

/** 비밀번호 입력칸이 있는지 본다. */
async function hasPasswordField(page) {
  return Boolean(await page.evaluate(() => document.querySelector('input[type="password"]') !== null));
}

/** 결과 한 줄. step 은 고정된 짧은 코드만 쓴다(본문 · 값 · 비밀번호를 넣지 않는다). */
function outcome(status, step) {
  return { status, step };
}

/** 구글 버튼 방식. 버튼 → 계정 선택 → 비밀번호 순서로 한 단계씩 간다. */
async function googleLogin(page, login) {
  if (!login.button) return outcome("failed", "no_button");
  await page.click(login.button);
  await page.waitForTimeout(STEP_WAIT_MS);
  if (await checkHuman(page)) return outcome("human_check", "after_button");
  if (!String(await page.url()).includes(GOOGLE_HOST)) return outcome("ok", "google_redirect");

  if (login.account) {
    await page.click(login.account);
    await page.waitForTimeout(STEP_WAIT_MS);
    if (await checkHuman(page)) return outcome("human_check", "after_account");
    if (!String(await page.url()).includes(GOOGLE_HOST)) return outcome("ok", "google_account");
  }

  if (!login.password || !(await hasPasswordField(page))) {
    return outcome("failed", "google_no_password_step");
  }
  if (typeof page.fill !== "function") return outcome("failed", "fill_unavailable");
  await page.fill(PASSWORD_FIELD, login.password);
  await page.waitForTimeout(STEP_WAIT_MS);
  await page.click(GOOGLE_NEXT);
  await page.waitForTimeout(STEP_WAIT_MS);
  if (await checkHuman(page)) return outcome("human_check", "after_password");
  if (String(await page.url()).includes(GOOGLE_HOST)) return outcome("failed", "google_still_open");
  return outcome("ok", "google_password");
}

/** 네이버 버튼 방식. 버튼을 누른 뒤 nid.naver.com 을 벗어났는지만 본다. */
async function naverLogin(page, login) {
  if (!login.button) return outcome("failed", "no_button");
  await page.click(login.button);
  await page.waitForTimeout(REDIRECT_WAIT_MS);
  if (await checkHuman(page)) return outcome("human_check", "after_button");
  if (String(await page.url()).includes(NAVER_LOGIN_HOST)) return outcome("failed", "naver_still_login");
  return outcome("ok", "naver_redirect");
}

/**
 * 로그인 화면에서 자동 로그인을 한 번 시도한다. 던지지 않고 {status, step} 을 돌려준다.
 * @param {object} page ego-browser 쪽 객체.
 * @param {object} login job.login (method · button · account · start_url · password?).
 * @returns {Promise<{status: "ok"|"human_check"|"failed", step: string}>} 시도 결과.
 */
export async function tryLogin(page, login) {
  if (!login || login.method === "none") return outcome("failed", "none");
  try {
    if (login.start_url) {
      await page.goto(login.start_url, { timeout: 45000 });
      await page.waitForTimeout(STEP_WAIT_MS);
    }
    if (await checkHuman(page)) return outcome("human_check", "before_click");
    if (login.method === "google_button") return await googleLogin(page, login);
    if (login.method === "naver_button") return await naverLogin(page, login);
    return outcome("failed", "unsupported_method");
  } catch {
    return outcome("failed", "exception");
  }
}

/**
 * 실행 한 번에 한 번만 시도한다. gate 는 실행마다 새로 만든 {tried: false} 객체다.
 * @param {{tried: boolean}} gate 이 실행의 시도 표식.
 * @param {object} page ego-browser 쪽 객체.
 * @param {object} login job.login.
 * @returns {Promise<{status: string, step: string} | null>} 이미 시도했으면 null.
 */
export async function attemptLoginOnce(gate, page, login) {
  if (gate.tried) return null;
  gate.tried = true;
  return tryLogin(page, login);
}
