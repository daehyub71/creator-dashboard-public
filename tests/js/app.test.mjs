// app.js 와 index.html 의 안전 규칙 검사. 서버 문자열은 textContent 로만 넣고, innerHTML 은 svgNode 한 곳(charts.js 출력만)에서만 쓴다.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const appSrc = readFileSync(new URL("../../server/static/app.js", import.meta.url), "utf8");
const indexSrc = readFileSync(new URL("../../server/static/index.html", import.meta.url), "utf8");

test("app_innerHTML_only_in_svgNode_helper", () => {
  const lines = appSrc.split("\n");
  const hits = lines.map((l, i) => [l, i]).filter(([l]) => /\.innerHTML\s*=/.test(l));
  assert.equal(hits.length, 1, "innerHTML 대입은 한 곳뿐이어야 한다");
  const fnStart = appSrc.lastIndexOf("function svgNode(", appSrc.indexOf("tpl.innerHTML"));
  assert.ok(fnStart >= 0 && fnStart < appSrc.indexOf("tpl.innerHTML"), "innerHTML 이 svgNode 안에 있어야 한다");
});

test("app_no_other_html_injection_apis", () => {
  assert.doesNotMatch(appSrc, /insertAdjacentHTML|outerHTML|document\.write|eval\(/);
});

test("app_index_loads_app_as_module_and_has_no_external_assets", () => {
  assert.match(indexSrc, /<script type="module" src="app\.js">/);
  assert.doesNotMatch(indexSrc, /https?:\/\//);
  assert.doesNotMatch(appSrc, /https?:\/\/(?!www\.w3\.org)/);
});

test("app_top_bar_drops_null_badge_instead_of_printing_null", () => {
  const body = appSrc.slice(appSrc.indexOf("function renderTop("), appSrc.indexOf("function renderMenu("));
  assert.match(body, /\.filter\(Boolean\)/, "머리 띠 자식 목록에서 null 을 걸러야 한다");
});

test("app_tabs_links_have_tab_class", () => {
  assert.match(appSrc, /\{ class: "tab", href: t\.href/);
});

test("app_imports_exist_in_their_modules", async () => {
  const pairs = [...appSrc.matchAll(/import \{([^}]+)\} from "\.\/([^"]+)";/g)];
  assert.ok(pairs.length >= 3, "import 를 찾아야 한다");
  for (const [, names, file] of pairs) {
    const mod = await import(new URL(`../../server/static/${file}`, import.meta.url));
    for (const name of names.split(",").map((n) => n.trim()).filter(Boolean)) {
      assert.ok(name in mod, `${file} 에 ${name} 이 export 되어 있어야 한다`);
    }
  }
});

test("app_overview_status_and_news_share_one_row", () => {
  const start = appSrc.indexOf("function renderBody(");
  const body = appSrc.slice(start, appSrc.indexOf("function renderBody(") + 1500);
  assert.match(body, /row-21/, "수집 상태 표와 최근 소식은 한 줄(row-21)에 나란히 둔다");
  assert.match(body, /renderNews\(model\.news\)/);
  assert.match(appSrc, /최근 소식/);
});

// 수집 상태(/api/status)는 화면을 다시 그릴 때마다 다시 받고, 탭이 다시 보일 때도 한 번 더 받는다.
function functionBody(src, name) {
  const start = src.indexOf(`async function ${name}(`);
  assert.ok(start >= 0, `${name} 함수가 있어야 한다`);
  const next = src.indexOf("\n}\n", start);
  return src.slice(start, next);
}

test("app_render_refetches_status_with_view", () => {
  const body = functionBody(appSrc, "renderFromCache");
  assert.match(body, /\/api\/status/, "다시 그릴 때 status 도 받아야 한다");
  assert.match(body, /\/api\/view/, "view 도 함께 받아야 한다");
});

test("app_status_update_keeps_previous_value_on_failure", () => {
  const body = functionBody(appSrc, "renderFromCache");
  // 실패(null)하면 이전 status 를 그대로 둔다.
  assert.match(body, /if \(\w+\) status = \w+;/, "null 이면 이전 status 를 유지해야 한다");
});

test("app_status_update_respects_request_sequence", () => {
  const body = functionBody(appSrc, "renderFromCache");
  const seqCheck = body.indexOf("if (mine !== seq) return;");
  const assignment = body.search(/if \(\w+\) status = \w+;/);
  assert.ok(seqCheck >= 0 && assignment > seqCheck, "옛 요청이 status 를 덮어쓰면 안 된다");
});

test("app_refetches_status_when_tab_becomes_visible", () => {
  assert.match(appSrc, /visibilitychange/);
  assert.match(appSrc, /document\.visibilityState === "visible"/);
});

test("app_collect_posts_with_dashboard_header_and_confirms_first", () => {
  const body = functionBody(appSrc, "startCollect");
  assert.match(body, /window\.confirm\(text\)/, "수집 전에 확인 창을 띄워야 한다");
  assert.match(appSrc, /method: "POST", headers: \{ "X-Dashboard": "1"/, "POST 에는 X-Dashboard 헤더가 있어야 한다");
  assert.match(appSrc, /fetch\("\/api\/collect"/);
});

test("app_collect_polls_status_until_not_running", () => {
  assert.match(appSrc, /POLL_MS = 10000/);
  assert.match(appSrc, /fresh\.collect\?\.running !== true/, "running 이 false 가 되면 멈추고 다시 그린다");
});

test("app_settings_route_uses_hash_and_fields_endpoint", () => {
  const body = functionBody(appSrc, "renderFromCache");
  assert.match(body, /isSettingsHash\(location\.hash\)/);
  assert.match(body, /\/api\/fields/);
});
