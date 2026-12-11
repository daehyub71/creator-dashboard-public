// browser/login.mjs 자동 로그인 테스트 (node --test, 의존성 없음). 가짜 쪽 객체만 쓴다.
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  HUMAN_CHECK_SIGNS,
  attemptLoginOnce,
  hasHumanCheck,
  tryLogin,
} from "../../browser/login.mjs";

const SITE = "https://site.example.com/";
const GOOGLE = "https://accounts.google.com/v3/signin";

/**
 * 가짜 쪽. 클릭 기록 · 입력 기록 · 기다린 시간을 남기고, onClick 표에 따라 주소 · 본문을 바꾼다.
 * fill 옵션이 false 면 fill 함수 자체가 없다(ego API 없음 가정).
 */
function fakePage({ url, text = "", passwordField = false, onClick = {}, fill = true }) {
  const state = { url, text, passwordField };
  const log = { clicks: [], fills: [], waits: [], gotos: [] };
  const page = {
    async url() {
      return state.url;
    },
    async goto(target) {
      log.gotos.push(target);
      state.url = target;
    },
    async click(selector) {
      log.clicks.push(selector);
      const change = onClick[selector];
      if (change) Object.assign(state, change);
    },
    async waitForTimeout(ms) {
      log.waits.push(ms);
    },
    async evaluate(fn) {
      const source = String(fn);
      if (source.includes("password")) return state.passwordField;
      return state.text;
    },
  };
  if (fill) {
    page.fill = async (selector, value) => {
      log.fills.push({ selector, value });
    };
  }
  return { page, log, state };
}

test("login_google_ok_after_account_pick", async () => {
  const { page, log } = fakePage({
    url: SITE + "login",
    onClick: {
      "text=구글 로그인": { url: GOOGLE },
      "text=a@example.com": { url: SITE + "done" },
    },
  });
  const result = await tryLogin(page, {
    method: "google_button",
    button: "text=구글 로그인",
    account: "text=a@example.com",
  });
  assert.deepEqual(result, { status: "ok", step: "google_account" });
  assert.deepEqual(log.clicks, ["text=구글 로그인", "text=a@example.com"]);
  assert.deepEqual(log.fills, []);
});

test("login_google_ok_on_direct_redirect", async () => {
  const { page } = fakePage({
    url: SITE + "login",
    onClick: { "text=구글 로그인": { url: SITE + "studio" } },
  });
  const result = await tryLogin(page, { method: "google_button", button: "text=구글 로그인" });
  assert.deepEqual(result, { status: "ok", step: "google_redirect" });
});

test("login_google_password_fills_and_submits", async () => {
  const { page, log } = fakePage({
    url: SITE + "login",
    passwordField: true,
    onClick: {
      "text=구글 로그인": { url: GOOGLE },
      "loc=role:button[name='다음']": { url: SITE + "done" },
    },
  });
  const result = await tryLogin(page, {
    method: "google_button",
    button: "text=구글 로그인",
    password: "pw-value-xyz",
  });
  assert.deepEqual(result, { status: "ok", step: "google_password" });
  assert.equal(log.fills.length, 1);
  assert.equal(log.fills[0].value, "pw-value-xyz");
});

test("login_google_without_password_step_fails", async () => {
  const { page, log } = fakePage({
    url: SITE + "login",
    onClick: { "text=구글 로그인": { url: GOOGLE } },
  });
  const result = await tryLogin(page, { method: "google_button", button: "text=구글 로그인" });
  assert.deepEqual(result, { status: "failed", step: "google_no_password_step" });
  assert.deepEqual(log.fills, []);
});

test("login_google_fill_missing_api_fails_without_typing", async () => {
  const { page, log } = fakePage({
    url: SITE + "login",
    passwordField: true,
    fill: false,
    onClick: { "text=구글 로그인": { url: GOOGLE } },
  });
  const result = await tryLogin(page, {
    method: "google_button",
    button: "text=구글 로그인",
    password: "pw-value-xyz",
  });
  assert.deepEqual(result, { status: "failed", step: "fill_unavailable" });
  assert.deepEqual(log.clicks, ["text=구글 로그인"]);
});

test("login_naver_ok_when_redirect_leaves_nid", async () => {
  const { page, log } = fakePage({
    url: SITE + "login",
    onClick: { "text=네이버 로그인": { url: SITE + "author" } },
  });
  const result = await tryLogin(page, { method: "naver_button", button: "text=네이버 로그인" });
  assert.deepEqual(result, { status: "ok", step: "naver_redirect" });
  assert.deepEqual(log.clicks, ["text=네이버 로그인"]);
});

test("login_naver_failed_when_still_on_nid", async () => {
  const { page } = fakePage({
    url: SITE + "login",
    onClick: { "text=네이버 로그인": { url: "https://nid.naver.com/nidlogin.login" } },
  });
  const result = await tryLogin(page, { method: "naver_button", button: "text=네이버 로그인" });
  assert.deepEqual(result, { status: "failed", step: "naver_still_login" });
});

test("login_human_check_before_any_click_stops", async () => {
  const { page, log } = fakePage({ url: "https://accounts.google.com/signin/v2/challenge/pwd" });
  const result = await tryLogin(page, { method: "google_button", button: "text=구글 로그인" });
  assert.deepEqual(result, { status: "human_check", step: "before_click" });
  assert.deepEqual(log.clicks, []);
});

test("login_human_check_after_button_stops_without_more_clicks", async () => {
  const { page, log } = fakePage({
    url: SITE + "login",
    onClick: { "text=구글 로그인": { url: GOOGLE, text: "2단계 인증을 완료하세요" } },
  });
  const result = await tryLogin(page, {
    method: "google_button",
    button: "text=구글 로그인",
    account: "text=a@example.com",
    password: "pw-value-xyz",
  });
  assert.deepEqual(result, { status: "human_check", step: "after_button" });
  assert.deepEqual(log.clicks, ["text=구글 로그인"]);
  assert.deepEqual(log.fills, []);
});

test("login_none_method_fails_immediately", async () => {
  const { page, log } = fakePage({ url: SITE + "login" });
  const result = await tryLogin(page, { method: "none" });
  assert.deepEqual(result, { status: "failed", step: "none" });
  assert.deepEqual(log.clicks, []);
  assert.deepEqual(log.gotos, []);
});

test("login_start_url_is_opened_first", async () => {
  const { page, log } = fakePage({
    url: SITE + "elsewhere",
    onClick: { "text=네이버 로그인": { url: SITE + "author" } },
  });
  const result = await tryLogin(page, {
    method: "naver_button",
    button: "text=네이버 로그인",
    start_url: SITE + "login",
  });
  assert.deepEqual(result, { status: "ok", step: "naver_redirect" });
  assert.deepEqual(log.gotos, [SITE + "login"]);
});

test("login_exception_becomes_failed_without_message", async () => {
  const { page } = fakePage({ url: SITE + "login" });
  page.click = async () => {
    throw new Error("비밀값 pw-value-xyz 가 섞인 오류");
  };
  const result = await tryLogin(page, { method: "naver_button", button: "text=네이버 로그인" });
  assert.deepEqual(result, { status: "failed", step: "exception" });
  assert.equal(JSON.stringify(result).includes("pw-value-xyz"), false);
});

test("login_attempt_only_once_per_run", async () => {
  const { page, log } = fakePage({
    url: SITE + "login",
    onClick: { "text=네이버 로그인": { url: SITE + "author" } },
  });
  const gate = { tried: false };
  const login = { method: "naver_button", button: "text=네이버 로그인" };
  const first = await attemptLoginOnce(gate, page, login);
  const second = await attemptLoginOnce(gate, page, login);
  assert.deepEqual(first, { status: "ok", step: "naver_redirect" });
  assert.equal(second, null);
  assert.deepEqual(log.clicks, ["text=네이버 로그인"]);
});

test("login_human_check_signs_constant_matches_case_insensitively", () => {
  for (const sign of ["2단계", "2-Step", "인증 코드", "보안 문자", "captcha", "recaptcha", "/challenge/"]) {
    assert.ok(HUMAN_CHECK_SIGNS.includes(sign), sign);
  }
  assert.equal(hasHumanCheck("Please solve the CAPTCHA", SITE), true);
  assert.equal(hasHumanCheck("", "https://x.example/challenge/abc"), true);
  assert.equal(hasHumanCheck("normal page", SITE), false);
});
