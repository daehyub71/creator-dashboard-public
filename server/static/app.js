// 화면 조립 · 서버 호출 · 해시 상태. 글자는 textContent 로만 넣고, SVG 는 charts.js 가 만든 것만 넣는다.
import { DEFAULT_DAYS, OVERVIEW_TAB, SETTINGS_TAB, buildHash, isSettingsHash, parseHash } from "./format.js";
import { barChart, hoverBoxLeft, iconSvg, nearestIndex, sparkSvg, stepIndex, trendChart } from "./charts.js";
import { buildCollect, buildModel, buildTabs, collectConfirmAll, collectConfirmSite, collectResultText, pickTrendOption } from "./model.js";

const NEXT_STEP = "다음 단계";
let status = null;
let seq = 0;
// 다음 그림 뒤에 스크롤할 요소 id (메뉴 · 확인 필요 배지가 정한다)
let scrollTarget = null;
// 그릴 차트 목록 {card, slot, draw(width)} — 창 크기가 바뀌면 이 목록만 다시 그린다
let chartJobs = [];
// 추이 카드에서 고른 지표 라벨 (카드 라벨 → 지표 라벨). 탭 · 기간을 바꿔도 같은 라벨이면 유지한다.
const trendChoice = new Map();
let resizeTimer = null;
// 「지금 수집」: 요청을 보내고 running 을 확인하기 전까지 pending. 실행 중이면 10초마다 상태를 받는다.
let collectPending = false;
let collectNote = "";
let pollTimer = null;
const POLL_MS = 10000;

/**
 * DOM 요소를 만든다. 문자열 자식은 textContent 로 들어간다. on 으로 시작하는 속성은 이벤트다.
 * @param {string} tag 태그 이름
 * @param {Record<string, unknown>} [props] 속성 (class · text · on…)
 * @param {...unknown} children 자식 (요소 · 문자열 · null)
 * @returns {HTMLElement} 요소
 */
function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") node.className = String(value);
    else if (key === "text") node.textContent = String(value);
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? "" : String(value));
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

/**
 * charts.js 가 만든 SVG 문자열을 노드로 바꾼다. 이 함수 밖에서는 innerHTML 을 쓰지 않는다.
 * @param {string} markup charts.js 의 출력 (라벨은 escapeHtml 을 거친 것)
 * @returns {Element | null} SVG 요소 (빈 문자열이면 null)
 */
function svgNode(markup) {
  if (!markup) return null;
  const tpl = document.createElement("template");
  tpl.innerHTML = markup;
  return tpl.content.firstElementChild;
}

/**
 * 아이콘 + 글 묶음 (상태 표시). 색만으로 구분하지 않는다.
 * @param {{icon: string, label: string, tone: string}} info statusInfo 결과
 * @returns {HTMLElement} 요소
 */
function statusBadge(info) {
  return el("span", { class: `status tone-${info.tone}` }, svgNode(iconSvg(info.icon)), el("span", { text: info.label }));
}

/**
 * 해시를 바꾸고 (같은 해시면 바로 다시 그리고) 그 뒤 scrollTarget 요소로 스크롤한다.
 * @param {string} href 이동할 해시
 * @param {string | null} target 스크롤할 요소 id
 * @returns {void}
 */
function goTo(href, target) {
  scrollTarget = target;
  if (location.hash === href) renderFromCache();
  else location.hash = href;
}

function renderTop(model) {
  const top = document.getElementById("topbar");
  const h = model.header;
  const badge = h.problemCount > 0
    ? el("button", {
        class: "badge",
        type: "button",
        onclick: () => goTo(buildHash({ tab: OVERVIEW_TAB, days: model.activeDays }), "status-section"),
        text: h.badgeText,
      })
    : null;
  // 기간 버튼(#days)은 HTML 에 있는 같은 요소를 머리 띠로 옮겨 쓴다. 설정 화면에서는 숨긴다.
  const days = document.getElementById("days");
  days.hidden = model.settings;
  const c = model.collect;
  const collectBtn = el("button", {
    class: "btn",
    type: "button",
    disabled: !c.enabled,
    title: c.title,
    onclick: () => startCollect(null),
    text: c.label,
  });
  const note = collectNote ? el("p", { class: "note", role: "status", text: collectNote }) : null;
  top.replaceChildren(
    ...[
      el("p", { class: "last-run", text: h.lastRunText }),
      badge,
      days,
      note,
      collectBtn,
    ].filter(Boolean),
  );
}

function renderMenu(model) {
  document.getElementById("menu").replaceChildren(
    ...model.menu.map((m) =>
      el("a", {
        class: "menu-item",
        href: m.href,
        "aria-current": m.current ? "page" : null,
        onclick: (event) => {
          event.preventDefault();
          goTo(m.href, m.target);
        },
        text: m.label,
      }),
    ),
  );
}

function renderTabs(model) {
  const nav = document.getElementById("tabs");
  nav.replaceChildren(
    ...model.tabs.map((t) =>
      el(
        "a",
        { class: "tab", href: t.href, "aria-current": t.active ? "page" : null },
        t.name,
        t.problem ? el("span", { class: "tab-dot", role: "img", "aria-label": "확인 필요" }) : null,
      ),
    ),
  );
}

function renderDays(model) {
  document.getElementById("days").replaceChildren(
    ...model.days.map((d) =>
      el("button", {
        type: "button",
        "aria-pressed": d.pressed ? "true" : "false",
        onclick: () => {
          location.hash = d.href;
        },
        text: d.label,
      }),
    ),
  );
}

function sectionHead(title, note) {
  return el("div", { class: "section-head" }, el("h3", { text: title }), note ? el("span", { class: "note", text: note }) : null);
}

function renderAlert(alert) {
  if (!alert) return null;
  return el(
    "section",
    { class: `alert tone-${alert.tone}`, "aria-label": "수집 경고" },
    el(
      "div",
      {},
      el("p", { class: "alert-title" }, svgNode(iconSvg(alert.icon)), el("span", { text: alert.title })),
      el("p", { class: "alert-detail", text: alert.detail }),
      alert.dataAsOf ? el("p", { class: "alert-detail", text: alert.dataAsOf }) : null,
    ),
    el("button", {
      class: "btn",
      type: "button",
      disabled: !alert.retry?.enabled,
      title: alert.retry?.title ?? NEXT_STEP,
      onclick: () => startCollect(alert.siteName),
      text: "다시 수집",
    }),
  );
}

function renderCards(cards) {
  if (!cards.length) return el("p", { class: "empty", text: "아직 값 없음" });
  return el(
    "div",
    { class: "grid" },
    ...cards.map((c) => {
      const body = [
        el("p", { class: "card-label", text: c.label }),
        el("p", { class: "card-value", text: c.display }),
        c.delta ? el("p", { class: `delta tone-${c.tone}`, text: c.delta }) : null,
        c.note ? el("p", { class: "note", text: c.note }) : null,
      ];
      return c.href
        ? el("a", { class: "card card-link", href: c.href }, ...body)
        : el("div", { class: "card" }, ...body);
    }),
  );
}

/**
 * 추이 카드 하나. 선택 지표가 여럿이면 머리에 전환 버튼을 둔다. 누르면 이 카드의 차트 · 범례 · 단위만 다시 그린다.
 * 차트는 카드 폭을 잰 뒤 drawCharts 가 넣는다.
 * @param {object} t buildModel 의 추이 항목
 * @returns {HTMLElement} 카드 요소
 */
function trendCard(t) {
  const card = el("section", { class: "card section" });
  const title = el("h3", {});
  const switches = [];
  const picker = t.options?.length > 1
    ? el(
        "div",
        { class: "days trend-switch", role: "group", "aria-label": `${t.label} 지표 선택` },
        ...t.options.map((o) => {
          const button = el("button", { type: "button", "aria-pressed": "false", text: o.label, onclick: () => choose(o.label) });
          switches.push({ label: o.label, button });
          return button;
        }),
      )
    : null;
  const body = el("div", { class: "trend-body" });
  card.append(el("div", { class: "section-head" }, title, picker), body);
  let job = null;

  // 지금 고른 지표로 머리 · 버튼 · 본문을 채운다. 그릴 차트 작업을 돌려준다(빈 값이면 null).
  const show = () => {
    const option = pickTrendOption(t, trendChoice.get(t.label));
    title.textContent = `${t.label}${option.unit ? ` (${option.unit})` : ""}`;
    for (const s of switches) s.button.setAttribute("aria-pressed", s.label === option.label ? "true" : "false");
    if (option.empty) {
      body.replaceChildren(el("p", { class: "empty", text: "아직 값 없음" }));
      return null;
    }
    const legend = option.kind === "line" && option.previous.length
      ? el(
          "span",
          { class: "legend" },
          el("span", {}, el("span", { class: "key" }), "이번 기간"),
          el("span", {}, el("span", { class: "key key-prev" }), "직전 기간"),
        )
      : null;
    const slot = el("div", { class: "chart-slot", tabindex: "0", "aria-label": `${option.summary}. 좌우 화살표로 점 이동, Esc 로 닫기` });
    body.replaceChildren(...[legend, slot].filter(Boolean));
    const next = {
      card,
      slot,
      kind: option.kind,
      build: (width) => (option.kind === "bars" ? barChart(option, { width }) : trendChart(option, { width })),
      chart: null,
      svg: null,
      layer: null,
      index: null,
    };
    attachHover(next);
    return next;
  };
  // 그릴 작업을 바꾼다: 이전 작업은 목록에서 빼고, 새 작업은 넣는다.
  const place = (next) => {
    chartJobs = chartJobs.filter((j) => j !== job);
    job = next;
    if (job) chartJobs.push(job);
  };
  const choose = (label) => {
    trendChoice.set(t.label, label);
    place(show());
    if (job) drawJob(job);
  };
  place(show());
  return card;
}

/**
 * 차트 칸에 마우스 · 키보드 동작을 붙인다. 칸 요소는 그릴 때마다 새로 만들지 않으므로 한 번만 붙인다.
 * @param {object} job 차트 작업 (slot · chart · svg · layer · index)
 * @returns {void}
 */
function attachHover(job) {
  const { slot } = job;
  slot.addEventListener("pointermove", (event) => {
    if (!job.chart || !job.svg) return;
    const rect = job.svg.getBoundingClientRect();
    if (!(rect.width > 0)) return;
    const x = (event.clientX - rect.left) * (job.chart.W / rect.width);
    showHover(job, nearestIndex(job.chart.xs, x));
  });
  slot.addEventListener("pointerleave", () => showHover(job, null));
  slot.addEventListener("focus", () => {
    if (job.chart) showHover(job, job.index ?? job.chart.xs.length - 1);
  });
  slot.addEventListener("blur", () => showHover(job, null));
  slot.addEventListener("keydown", (event) => {
    if (!job.chart) return;
    if (event.key === "ArrowRight" || event.key === "ArrowLeft") {
      event.preventDefault();
      showHover(job, stepIndex(job.index, event.key === "ArrowRight" ? 1 : -1, job.chart.xs.length));
    } else if (event.key === "Escape") {
      showHover(job, null);
    }
  });
}

/**
 * 점 하나의 세로선(추이만) · 값 상자를 그린다. index 가 null 이면 지운다. 상자는 차트 칸 밖으로 나가지 않는다.
 * @param {object} job 차트 작업
 * @param {number | null} index 점 index
 * @returns {void}
 */
function showHover(job, index) {
  job.index = index ?? null;
  if (!job.layer || !job.chart || !job.svg) return;
  job.layer.replaceChildren();
  if (job.index === null) return;
  const scale = job.svg.getBoundingClientRect().width > 0 ? job.svg.getBoundingClientRect().width / job.chart.W : 1;
  const px = job.chart.xs[job.index] * scale;
  if (job.kind !== "bars") job.layer.append(el("div", { class: "hover-line", style: `left:${px}px` }));
  const box = el(
    "div",
    { class: "hover-box" },
    ...job.chart.lines(job.index).map((text, i) => el("p", { class: i === 0 ? "hover-title" : null, text })),
  );
  job.layer.append(box);
  box.style.left = `${hoverBoxLeft(px, box.offsetWidth, job.slot.clientWidth)}px`;
}

/**
 * 구성 막대 카드 하나 (유입 경로 · 수입 출처 등).
 * @param {object} b buildModel 의 구성 항목
 * @returns {HTMLElement} 카드 요소
 */
function breakdownCard(b) {
  return el(
    "section",
    { class: "card section" },
    sectionHead(b.label, b.note),
    b.items.length
      ? el(
          "ul",
          { class: "bars" },
          ...b.items.map((it) =>
            el(
              "li",
              {},
              el("span", { text: it.name }),
              el("span", { class: "num", text: it.display }),
              el("div", { class: "bar-track", role: "img", "aria-label": `${it.name} ${it.pct}%` },
                el("div", { class: "bar-fill", style: `width:${it.pct}%` })),
            ),
          ),
        )
      : el("p", { class: "empty", text: "아직 값 없음" }),
  );
}

/**
 * 추이 · 구성 배치. 첫 추이와 첫 구성을 한 줄에 (2:1), 나머지는 두 개씩.
 * @param {object[]} trends buildModel 의 추이
 * @param {object[]} breakdowns buildModel 의 구성
 * @returns {HTMLElement[]} 줄 목록
 */
function chartRows(trends, breakdowns) {
  if (!trends.length && !breakdowns.length) return [el("p", { class: "empty", text: "아직 값 없음" })];
  const rows = [];
  const lead = trends[0] ? trendCard(trends[0]) : null;
  const leadB = breakdowns[0] ? breakdownCard(breakdowns[0]) : null;
  if (lead && leadB) rows.push(el("div", { class: "row-21" }, lead, leadB));
  else if (lead || leadB) rows.push(lead ?? leadB);
  const rest = [...trends.slice(1).map(trendCard), ...breakdowns.slice(1).map(breakdownCard)];
  if (rest.length) rows.push(el("div", { class: "row-pair" }, ...rest));
  return rows;
}

function renderTable(t) {
  const head = el("tr", {}, ...t.columns.map((c) => el("th", { scope: "col", class: c.right ? "num" : null, text: c.label })));
  const body = t.rows.map((row) =>
    el(
      "tr",
      {},
      ...row.map((cell, i) => {
        const col = t.columns[i];
        const align = col?.right ? "num" : null;
        if (i === 0 && !cell.spark) return el("th", { scope: "row", text: cell.text });
        if (cell.spark) {
          const svg = svgNode(sparkSvg(cell.values, cell.label));
          return el("td", { class: align }, svg ?? el("span", { class: "note", text: "-" }));
        }
        return el("td", { class: align, text: cell.text });
      }),
    ),
  );
  return el(
    "section",
    { class: "section" },
    sectionHead(t.label, t.note),
    el("div", { class: "table-wrap" }, el("table", {}, el("thead", {}, head), el("tbody", {}, ...body))),
  );
}

/**
 * 최근 소식 카드. 항목 표식은 글자 + 색, 제목에 상태 글이 들어 있어 색만으로 구분하지 않는다.
 * @param {object[]} items buildNews 결과
 * @returns {HTMLElement} 카드
 */
function renderNews(items) {
  const body = items.length
    ? el(
        "ul",
        { class: "news-list" },
        ...items.map((n) =>
          el(
            "li",
            { class: "news-item" },
            el("span", { class: `news-mark is-${n.tone}`, text: n.mark }),
            el("div", { class: "news-body" }, el("p", { class: "news-title", text: n.title }), el("p", { class: "note", text: n.whenText })),
          ),
        ),
      )
    : el(
        "div",
        { class: "news-empty" },
        el("img", { class: "news-empty-art", src: "img/empty-news.jpg", alt: "", width: "220" }),
        el("p", { class: "news-empty-title", text: "최근 14일 동안 소식 없음" }),
        el("p", { class: "note", text: "수집이 이틀 이상 쌓이면 늘어난 값도 보여요" }),
      );
  return el("section", { class: "card section", id: "news-section", "aria-label": "최근 소식" }, sectionHead("최근 소식"), body);
}

function renderStatusTable(rows) {
  if (!rows.length) return el("p", { class: "empty", text: "아직 값 없음" });
  return el(
    "div",
    { class: "table-wrap" },
    el(
      "table",
      {},
      el(
        "thead",
        {},
        el("tr", {}, ...["사이트", "상태", "마지막 성공", "지표", "빠진 날", "원본"].map((h) => el("th", { scope: "col", text: h }))),
      ),
      el(
        "tbody",
        {},
        ...rows.map((r) =>
          el(
            "tr",
            {},
            el("th", { scope: "row", text: r.name }),
            el("td", {}, statusBadge(r.info)),
            el("td", { text: r.lastOk }),
            el("td", { class: "num", text: r.metrics }),
            el("td", { text: r.missing }),
            el("td", {}, el("a", { href: r.href }, "원본 보기")),
          ),
        ),
      ),
    ),
  );
}

function renderSiteStatus(rows, raw) {
  const row = rows[0];
  const files = raw.files.length
    ? el("ul", { class: "raw-list" }, ...raw.files.map((f) => el("li", {}, el("a", { href: f.url, target: "_blank", rel: "noopener noreferrer", text: f.name }))))
    : el("p", { class: "empty", text: "원본 파일 없음" });
  const info = row
    ? el(
        "div",
        { class: "note" },
        el("p", {}, statusBadge(row.info)),
        el("p", { text: `마지막 성공 ${row.lastOk} · 쪽 ${row.pages} · 지표 ${row.metrics} · 빠진 날 ${row.missing}` }),
        row.message ? el("p", { text: row.message }) : null,
      )
    : el("p", { class: "empty", text: "아직 값 없음" });
  return el(
    "section",
    { class: "card section", id: "site-status" },
    sectionHead("수집 상태 · 원본", raw.date ? `${raw.date} 수집` : ""),
    info,
    files,
  );
}

/**
 * 차트 카드마다 실제 폭(카드 폭 − 좌우 안쪽 여백)을 재서 SVG 를 넣는다. 글자 크기가 화면 폭에 따라 변하지 않게 한다.
 * 다시 그리면 값 상자는 닫힌 상태로 돌아간다.
 * @returns {void}
 */
function drawCharts() {
  for (const job of chartJobs) drawJob(job);
}

/**
 * 차트 작업 하나를 카드 폭에 맞춰 그린다(전환 버튼이 이 카드만 다시 그릴 때도 쓴다).
 * @param {object} job 차트 작업
 * @returns {void}
 */
function drawJob(job) {
  const cs = getComputedStyle(job.card);
  const inner = job.card.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
  job.chart = job.build(inner);
  job.svg = svgNode(job.chart.svg);
  job.index = null;
  job.layer = el("div", { class: "hover-layer", "aria-hidden": "true" });
  job.slot.replaceChildren(...[job.svg, job.layer].filter(Boolean));
}

/**
 * 전체 요약 배너 한 칸: 칩 하나(이름 · 값 · 증감 글).
 * @param {{label: string, value: string, detail: string, tone: string}} chip 칩 값
 * @returns {Element} 칩 노드
 */
function renderChip(chip) {
  return el(
    "div",
    { class: "hero-chip" },
    el("span", { class: "chip-label", text: chip.label }),
    el("span", { class: "chip-value", text: chip.value }),
    chip.detail ? el("span", { class: `chip-detail tone-${chip.tone}`, text: chip.detail }) : null,
  );
}

/**
 * 전체 요약 배너: 날짜 줄 · 제목 · 부제 · 요약 칩 3개.
 * @param {object} model buildModel 결과
 * @returns {Element} 배너 노드
 */
function renderHero(model) {
  return el(
    "section",
    { class: "hero hero-overview", "aria-label": "요약" },
    el(
      "div",
      { class: "hero-text" },
      el("p", { class: "hero-kicker", text: model.title.todayText }),
      el("h2", { class: "hero-title", text: model.title.name }),
      el("p", { class: "hero-sub", text: [model.title.subtitle, model.title.periodText].filter(Boolean).join(" · ") }),
    ),
    el("div", { class: "hero-chips" }, model.title.chips.map(renderChip)),
  );
}

/**
 * 사이트 탭 그림 띠: 분류 줄 · 제목 · 부제. 그림은 category 로 고른다.
 * @param {object} model buildModel 결과
 * @returns {Element} 띠 노드
 */
function renderBand(model) {
  const category = model.title.category === "sales" ? "sales" : "channel";
  return el(
    "section",
    { class: `hero hero-band is-${category}` },
    el(
      "div",
      { class: "hero-text" },
      el("p", { class: "hero-kicker", text: model.title.kicker }),
      el("h2", { class: "hero-title", text: model.title.name }),
      el("p", { class: "hero-sub", text: model.title.periodText }),
    ),
  );
}

function renderBody(model) {
  const main = document.getElementById("main");
  chartJobs = [];
  if (model.viewError) {
    main.replaceChildren(el("p", { class: "empty", role: "status", text: "서버에 연결 못 함" }));
    return;
  }
  const head = model.isOverview ? renderHero(model) : renderBand(model);
  const parts = [head, renderAlert(model.alert), renderCards(model.cards), chartRows(model.trends, model.breakdowns)];
  if (model.isOverview) {
    parts.push(
      el(
        "div",
        { class: "row-21" },
        el("section", { class: "section", id: "status-section" }, sectionHead("수집 상태"), renderStatusTable(model.statusRows)),
        renderNews(model.news),
      ),
    );
  } else {
    parts.push(...model.tables.map(renderTable));
    parts.push(renderSiteStatus(model.statusRows, model.raw));
  }
  main.replaceChildren(...parts.flat().filter(Boolean));
  drawCharts();
  const target = scrollTarget;
  scrollTarget = null;
  if (target) document.getElementById(target)?.scrollIntoView?.({ block: "start" });
}

/**
 * 현재 해시의 상태로 화면을 그린다. 뷰는 매번 새로 받는다.
 * @returns {Promise<void>} 그리기 끝
 */
async function renderFromCache() {
  const tabIds = buildTabs(status).map((t) => t.id);
  const settings = isSettingsHash(location.hash);
  const state = parseHash(location.hash, tabIds);
  const mine = ++seq;
  const tabName = settings ? "지표 설정" : buildTabs(status).find((t) => t.id === state.tab)?.name ?? "크리에이터 대시보드";
  document.title = `${tabName} · 크리에이터 대시보드`;
  const model0 = buildModel({ status, view: null, tab: state.tab, days: state.days, settings, collectPending });
  renderTop(model0);
  renderMenu(model0);
  renderTabs(model0);
  renderDays(model0);
  document.getElementById("main").replaceChildren(el("p", { class: "empty", text: "불러오는 중…" }));

  // 수집 상태와 뷰를 함께 받는다. 받기에 실패하면(null) 이전 status 를 그대로 둔다.
  const [freshStatus, view, fields] = await Promise.all([
    getJson("/api/status"),
    settings ? Promise.resolve(null) : getJson(`/api/view?tab=${encodeURIComponent(state.tab)}&days=${state.days}`),
    settings ? getJson("/api/fields") : Promise.resolve(null),
  ]);
  if (mine !== seq) return;
  if (freshStatus) status = freshStatus;
  ensurePolling();
  const model = buildModel({ status, view, tab: state.tab, days: state.days, settings, fields, collectPending });
  if (settings) renderSettings(model);
  else renderBody(model);
}

/**
 * 지표 설정 화면 (읽기 전용). 설정은 config/dashboard.json 을 고쳐서 바꾼다.
 * @param {object} model buildModel 결과 (settings: true)
 * @returns {void}
 */
function renderSettings(model) {
  const main = document.getElementById("main");
  chartJobs = [];
  const head = el(
    "div",
    { class: "page-head" },
    el("h2", { text: model.title.name }),
    el("p", { class: "sub", text: model.title.subtitle }),
  );
  const data = model.settingsData;
  if (data.error) {
    main.replaceChildren(head, el("p", { class: "empty", role: "status", text: "서버에 연결 못 함" }));
    return;
  }
  const intro = el("p", {
    class: "note section",
    text: "설정을 바꾸려면 config/dashboard.json 을 고친 뒤 서버를 다시 띄우세요 (scripts/install_launchd.sh install-server)",
  });
  const configTable = plainTable(
    "설정된 항목",
    ["탭", "구분", "라벨", "지표 키", "집계", "형식"],
    data.rows.map((r) => [r.tab, r.group, r.label, r.keys, r.agg, r.format]),
    "설정된 항목 없음",
  );
  const dbTable = plainTable(
    "DB 에 있는 지표",
    ["사이트", "지표 키", "줄 수", "처음", "마지막", "설정"],
    data.dbRows.map((r) => [r.site, r.key, r.rows, r.first, r.last, r.used ? "사용 중" : "미사용"]),
    "DB 에 지표 없음",
  );
  main.replaceChildren(head, intro, configTable, dbTable);
}

/**
 * 글 표 하나 (첫 열은 행 머리). 값은 모두 textContent 로 넣는다.
 * @param {string} title 표 제목
 * @param {string[]} headers 열 머리
 * @param {string[][]} rows 행 목록
 * @param {string} emptyText 행이 없을 때 글
 * @returns {HTMLElement} 카드
 */
function plainTable(title, headers, rows, emptyText) {
  if (!rows.length) return el("section", { class: "card section" }, sectionHead(title), el("p", { class: "empty", text: emptyText }));
  return el(
    "section",
    { class: "card section" },
    sectionHead(title),
    el(
      "div",
      { class: "table-wrap" },
      el(
        "table",
        {},
        el("thead", {}, el("tr", {}, ...headers.map((h) => el("th", { scope: "col", text: h })))),
        el(
          "tbody",
          {},
          ...rows.map((r) => el("tr", {}, ...r.map((c, i) => (i === 0 ? el("th", { scope: "row", text: c }) : el("td", { text: c }))))),
        ),
      ),
    ),
  );
}

/**
 * 같은 출처의 JSON 을 받는다. 실패하면 null.
 * @param {string} url 요청 주소
 * @returns {Promise<any>} 응답 JSON 또는 null
 */
async function getJson(url) {
  try {
    const res = await fetch(url, { headers: { accept: "application/json" } });
    if (!res.ok) return null;
    return await res.json();
  } catch {
    return null;
  }
}

/**
 * 「지금 수집」 · 「다시 수집」 공통 흐름. 확인 창 → POST → 결과 글. 시작되면 상태를 주기적으로 받는다.
 * @param {string | null} siteName 사이트 탭에서 누르면 그 사이트 이름, 머리 띠에서 누르면 null
 * @returns {Promise<void>} 흐름 끝
 */
async function startCollect(siteName) {
  const names = buildCollect(status, false).eligibleNames;
  const text = siteName ? collectConfirmSite(siteName) : collectConfirmAll(names);
  if (!window.confirm(text)) return;
  const result = await postCollect();
  collectNote = collectResultText(result.httpStatus, result.body) ?? "";
  if (result.httpStatus === 202) collectPending = true;
  ensurePolling();
  await renderFromCache();
}

/**
 * POST /api/collect. 헤더 X-Dashboard 가 필요하다.
 * @returns {Promise<{httpStatus: number, body: any}>} 응답 상태 (연결 실패는 0)
 */
async function postCollect() {
  try {
    const res = await fetch("/api/collect", { method: "POST", headers: { "X-Dashboard": "1", accept: "application/json" } });
    let body = null;
    try {
      body = await res.json();
    } catch {
      body = null;
    }
    return { httpStatus: res.status, body };
  } catch {
    return { httpStatus: 0, body: null };
  }
}

/**
 * 수집이 도는 동안만 10초마다 상태를 받는다. 이미 도는 타이머가 있으면 그대로 둔다.
 * @returns {void}
 */
function ensurePolling() {
  if (pollTimer === null && (status?.collect?.running === true || collectPending)) schedulePoll();
}

function schedulePoll() {
  pollTimer = setTimeout(pollTick, POLL_MS);
}

/**
 * 상태 한 번 받기. running 이 false 가 되면 멈추고 화면을 다시 그린다.
 * @returns {Promise<void>} 한 번 끝
 */
async function pollTick() {
  pollTimer = null;
  const fresh = await getJson("/api/status");
  if (!fresh) {
    schedulePoll();
    return;
  }
  status = fresh;
  if (fresh.collect?.running !== true) {
    collectPending = false;
    await renderFromCache();
    return;
  }
  schedulePoll();
}

async function init() {
  status = await getJson("/api/status");
  window.addEventListener("hashchange", () => renderFromCache());
  // 탭이 다시 보이면 수집 상태가 바뀌었을 수 있으니 한 번 더 그린다.
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") renderFromCache();
  });
  // 창 크기가 바뀌면 차트만 다시 그린다 (150ms 디바운스)
  window.addEventListener("resize", () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(drawCharts, 150);
  });
  if (!location.hash) {
    history.replaceState(null, "", buildHash({ tab: OVERVIEW_TAB, days: DEFAULT_DAYS }));
  }
  await renderFromCache();
}

init();
