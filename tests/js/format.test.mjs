// server/static/format.js 순수 함수 테스트 (node --test, 의존성 없음).
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  escapeHtml,
  fmtInt,
  statusInfo,
  isProblem,
  parseHash,
  buildHash,
  fmtDateTime,
  fmtShortDate,
  safeRawUrl,
  isSettingsHash,
} from "../../server/static/format.js";

test("format_escapeHtml_escapes_five_characters", () => {
  assert.equal(escapeHtml(`<a href="x">'&'</a>`), "&lt;a href=&quot;x&quot;&gt;&#39;&amp;&#39;&lt;/a&gt;");
});

test("format_escapeHtml_handles_null_and_numbers", () => {
  assert.equal(escapeHtml(null), "");
  assert.equal(escapeHtml(undefined), "");
  assert.equal(escapeHtml(12), "12");
});

test("format_fmtInt_groups_thousands", () => {
  assert.equal(fmtInt(48210), "48,210");
  assert.equal(fmtInt(-1234), "-1,234");
  assert.equal(fmtInt(0), "0");
  assert.equal(fmtInt(999), "999");
  assert.equal(fmtInt(undefined), "-");
  assert.equal(fmtInt("abc"), "-");
});

test("format_statusInfo_every_known_status_has_text_and_icon", () => {
  const known = ["ok", "partial", "login_required", "layout_changed", "timeout", "browser_down", "error"];
  for (const key of known) {
    const info = statusInfo(key);
    assert.equal(info.key, key);
    assert.ok(info.label.length > 0, `${key} 글 없음`);
    assert.ok(info.icon.length > 0, `${key} 아이콘 없음`);
    assert.notEqual(info.tone, "neutral", `${key} 등급 없음`);
  }
  assert.equal(statusInfo("login_required").label, "로그인 필요");
  assert.equal(statusInfo("login_required").icon, "lock");
  assert.equal(statusInfo("ok").label, "정상");
});

test("format_statusInfo_unknown_is_neutral_question", () => {
  const info = statusInfo("weird");
  assert.equal(info.label, "알 수 없음");
  assert.equal(info.icon, "question");
  assert.equal(info.tone, "neutral");
});

test("format_isProblem_only_ok_is_clean", () => {
  assert.equal(isProblem("ok"), false);
  assert.equal(isProblem("partial"), true);
  assert.equal(isProblem(undefined), true);
});

test("format_parseHash_defaults_to_overview_and_30_days", () => {
  assert.deepEqual(parseHash("", ["overview", "youtube"]), { tab: "overview", days: 30 });
  assert.deepEqual(parseHash("#tab=youtube&days=90", ["overview", "youtube"]), { tab: "youtube", days: 90 });
});

test("format_parseHash_rejects_unknown_tab_and_odd_days", () => {
  assert.deepEqual(parseHash("#tab=nope&days=45", ["overview", "youtube"]), { tab: "overview", days: 30 });
  assert.deepEqual(parseHash("#tab=youtube&days=7", ["overview", "youtube"]), { tab: "youtube", days: 7 });
});

test("format_buildHash_roundtrips_with_parseHash", () => {
  const hash = buildHash({ tab: "bookk", days: 7 });
  assert.equal(hash, "#tab=bookk&days=7");
  assert.deepEqual(parseHash(hash, ["overview", "bookk"]), { tab: "bookk", days: 7 });
});

test("format_fmtDateTime_and_shortDate", () => {
  assert.equal(fmtDateTime("2026-12-10T10:34:51"), "2026-12-10 10:34");
  assert.equal(fmtDateTime(""), "");
  assert.equal(fmtShortDate("2026-12-08"), "12-08");
  assert.equal(fmtShortDate("2026-12"), "2026-12");
});

test("format_safeRawUrl_allows_only_raw_relative_paths", () => {
  assert.equal(safeRawUrl("/raw/2026-12-10/youtube/analytics_daily.json"), "/raw/2026-12-10/youtube/analytics_daily.json");
  assert.equal(safeRawUrl("https://evil.example/x"), null);
  assert.equal(safeRawUrl("//evil.example/x"), null);
  assert.equal(safeRawUrl("/raw/../secret"), null);
  assert.equal(safeRawUrl("javascript:alert(1)"), null);
  assert.equal(safeRawUrl(undefined), null);
});

test("format_isSettingsHash_detects_settings_tab_only", () => {
  assert.equal(isSettingsHash("#tab=settings"), true);
  assert.equal(isSettingsHash("#tab=youtube&days=30"), false);
  assert.equal(isSettingsHash(""), false);
});
