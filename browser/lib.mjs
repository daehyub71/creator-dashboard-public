// 브라우저 스크립트가 함께 쓰는 순수 함수 모음 (ego-browser API 를 쓰지 않는다).

/** 쪽 종류별 저장 파일 이름 규칙. */
const KIND_SUFFIX = { text: ".txt", snapshot: ".snap.txt", screenshot: ".png", chart: ".chart.json" };

/**
 * 최종 URL 이 로그인 화면인지 본다.
 * @param {string} url 최종 URL.
 * @param {string[]} signs 로그인 화면을 알리는 문자열 목록.
 * @returns {boolean} 표식 중 하나라도 들어 있으면 true.
 */
export function isLoginUrl(url, signs) {
  return signs.some((sign) => sign.length > 0 && url.includes(sign));
}

/**
 * 쪽 id 와 종류로 저장 파일 이름을 만든다.
 * @param {string} pageId 쪽 id.
 * @param {"text"|"snapshot"|"screenshot"|"chart"} kind 저장 종류.
 * @returns {string} 파일 이름.
 */
export function fileName(pageId, kind) {
  const suffix = KIND_SUFFIX[kind];
  if (suffix === undefined) throw new Error(`알 수 없는 저장 종류: ${kind}`);
  return `${pageId}${suffix}`;
}

/**
 * 페이지 안의 Chart.js 차트를 읽는 함수. 페이지 안에서 실행되므로 바깥 변수를 쓰지 않는다.
 * Chart 가 없으면 빈 목록이다. 값 정리는 normalizeCharts 가 한다.
 * @returns {object[]} 차트마다 { type, labels, datasets: [{label, data}] } 원본.
 */
export function readChartsInPage() {
  const instances = window.Chart?.instances ?? {};
  return Object.values(instances).map((chart) => ({
    type: chart?.config?.type ?? chart?.type ?? "",
    labels: chart?.data?.labels ?? [],
    datasets: (chart?.data?.datasets ?? []).map((d) => ({
      label: d?.label ?? "",
      data: (d?.data ?? []).map((v) => (typeof v === "number" && Number.isFinite(v) ? v : null)),
    })),
  }));
}

/**
 * 차트 원본을 저장 모양으로 정리한다: labels 는 문자열, data 는 숫자 또는 null.
 * @param {unknown} raw readChartsInPage 의 결과(아니면 빈 목록).
 * @returns {{type: string, labels: string[], datasets: {label: string, data: (number|null)[]}[]}[]} 정리된 차트 목록.
 */
export function normalizeCharts(raw) {
  if (!Array.isArray(raw)) return [];
  return raw.map((chart) => ({
    type: String(chart?.type ?? ""),
    labels: (Array.isArray(chart?.labels) ? chart.labels : []).map((label) => String(label ?? "")),
    datasets: (Array.isArray(chart?.datasets) ? chart.datasets : []).map((d) => ({
      label: String(d?.label ?? ""),
      data: (Array.isArray(d?.data) ? d.data : []).map((v) =>
        typeof v === "number" && Number.isFinite(v) ? v : null,
      ),
    })),
  }));
}

/**
 * 차트가 바뀌었는지 비교하는 짧은 표식(차트 수 · 첫 · 끝 라벨 · 라벨 수).
 * @param {object[]} charts normalizeCharts 의 결과.
 * @returns {string} 표식 글자.
 */
export function chartKey(charts) {
  return JSON.stringify(
    charts.map((c) => [c.type, c.labels.length, c.labels[0] ?? "", c.labels.at(-1) ?? ""]),
  );
}

/**
 * 파일 이름으로 안전한 문자열을 만든다. [A-Za-z0-9._-] 밖은 "_", 최대 80자, 빈 값은 "_".
 * @param {string} name 원래 이름.
 * @returns {string} 안전한 이름.
 */
export function safeName(name) {
  const cleaned = String(name).replace(/[^A-Za-z0-9._-]/g, "_").slice(0, 80);
  return cleaned.length > 0 ? cleaned : "_";
}

/**
 * 내려받은 파일 이름: `<쪽 id>__<안전한 원래 이름>`.
 * @param {string} pageId 쪽 id.
 * @param {string} suggested 브라우저가 제안한 파일 이름.
 * @returns {string} 저장 파일 이름.
 */
export function downloadName(pageId, suggested) {
  return `${pageId}__${safeName(suggested)}`;
}

/**
 * 사람 속도 간격(밀리초, 1.5~3초). 과거 채우기의 클릭 사이에 쓴다 (N3).
 * @param {number} random 0 이상 1 미만 난수.
 * @returns {number} 간격(ms).
 */
export function pacingMs(random) {
  return 1500 + Math.floor(random * 1500);
}

/**
 * 오류를 한 줄 200자 이내 문자열로 줄인다(비밀값이 긴 본문에 섞이는 것을 줄인다).
 * @param {unknown} err 오류 객체 또는 값.
 * @returns {string} 첫 줄, 최대 200자.
 */
export function shortError(err) {
  const message = String(err?.message ?? err);
  return message.split("\n")[0].slice(0, 200);
}
