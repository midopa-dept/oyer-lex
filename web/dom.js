// DOM 을 만드는 유일한 길. 글자는 언제나 텍스트 노드로 들어간다(HTML 글을 해석해 넣는 길은 없다).
const SVG = "http://www.w3.org/2000/svg";

export function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "on") for (const [ev, fn] of Object.entries(v)) el.addEventListener(ev, fn);
    else if (k === "data") Object.assign(el.dataset, v);
    else if (k === "class") el.className = v;
    else el.setAttribute(k, v === true ? "" : String(v));
  }
  add(el, kids);
  return el;
}

export function add(el, kids) {
  for (const k of [kids].flat(Infinity)) {
    if (k === null || k === undefined || k === false || k === "") continue;
    el.append(k instanceof Node ? k : document.createTextNode(String(k)));
  }
  return el;
}

export function svg(tag, props, ...kids) {
  const el = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(props || {})) el.setAttribute(k, String(v));
  return add(el, kids);
}

export const icon = (name) => svg("svg", { class: "ico", "aria-hidden": "true" }, svg("use", { href: `#i-${name}` }));

export const $ = (id) => document.getElementById(id);
export const show = (el, ...kids) => { el.replaceChildren(); return add(el, kids); };
export const quiet = (text) => h("p", { class: "quiet" }, text);

export function fail(err, retry) {
  return h("div", { class: "fail", role: "alert" }, h("p", {}, err.message || "읽지 못했습니다."),
    retry && h("button", { type: "button", class: "btn", on: { click: retry } }, "다시 읽기"));
}

let toastTimer = 0;
export function toast(text, action) {
  const box = $("toast");
  clearTimeout(toastTimer);
  show(box, h("span", {}, text),
    action && h("button", { type: "button", on: { click: () => { box.hidden = true; action.run(); } } }, action.label));
  box.hidden = false;
  toastTimer = setTimeout(() => { box.hidden = true; }, action ? 7000 : 3200);
}

export function dropToast() { clearTimeout(toastTimer); $("toast").hidden = true; }

let turn = 0;
/** 시트가 몇 번째로 그려졌는지. 닫혔으면 0. 늦게 온 답이 지금 시트의 것인지 가린다. */
export const sheetTurn = () => ($("sheet").open ? turn : 0);

function draw(d, title, close, body) {
  turn++;
  show(d, h("div", { class: "sheet-head" }, h("h2", { id: "sheet-title" }, title),
    close && h("button", { type: "button", class: "btn", on: { click: () => d.close() } }, "닫기")), h("div", { class: "sheet-body" }, body));
}

export function openSheet(title, ...body) {
  const d = $("sheet");
  if (d.open && d.dataset.side) d.close();
  delete d.dataset.side;
  draw(d, title, true, body);
  if (!d.open) d.showModal();
  d.scrollTop = 0;
  return d;
}

// ── 넓은 화면의 오른쪽 칸 ─────────────────────────────────────
// 같은 창을 넓은 화면에서는 가리지 않는 오른쪽 칸으로, 좁은 화면에서는 아래에서 올라오는 창으로 연다.

const wide = matchMedia("(min-width: 1024px)");
let home = null, homing = false;      // 아무것도 펼치지 않았을 때 오른쪽 칸에 둘 것(차례)
export const split = () => wide.matches && document.documentElement.dataset.split === "1";

export function openSide(title, ...body) {
  if (!split()) return openSheet(title, ...body);
  const d = $("sheet");
  if (d.open && !d.dataset.side) d.close();
  d.dataset.side = homing ? "home" : "on";
  draw(d, title, !homing, body);
  if (!d.open) {
    const was = document.activeElement;
    d.show();
    if (was?.isConnected && was !== document.body) was.focus({ preventScroll: true }); else document.activeElement?.blur();
  }
  d.scrollTop = 0;
  return d;
}

export function setSideHome(fn) {
  home = fn;
  goHome();
}

function goHome() {
  const d = $("sheet");
  if (!home || !split() || (d.open && d.dataset.side !== "home")) return;
  homing = true;
  try { home(); } finally { homing = false; }
}

/** 창 안의 링크를 따라갈 때. 옆에 붙은 칸은 그대로 두고, 화면을 가린 창만 닫는다. */
export const leaveSheet = () => { if (!$("sheet").dataset.side) $("sheet").close(); };

$("sheet").addEventListener("close", (e) => { if (!e.target.open) { delete e.target.dataset.side; goHome(); } });
// 창 폭을 조절하는 동안 스치는 변화로 펼쳐 둔 것을 닫지 않는다. 자리가 잡힌 뒤에 정말 바뀌었으면 옮긴다
let was = wide.matches, settling = 0;
wide.addEventListener("change", () => {
  clearTimeout(settling);
  settling = setTimeout(() => {
    if (wide.matches === was) return;
    was = wide.matches;
    if ($("sheet").open && $("sheet").dataset.side) $("sheet").close(); else goHome();
  }, 200);
});

/** 새 판을 받지 못한 채 시행 기간이 지난 조문. 글은 그대로 보이되 이 표시를 붙인다. */
export const lapsedBadge = (on) => on && h("b", { class: "badge lapsed" }, "시행일 경과 · 최신 원문 확인");
/** 앞으로 시행될 글만 색인에 있는 조문. 새 조문이라고도, 지금 효력이 없다고도 말하지 않는다. 지금의 글이 따로 있을 수 있다. */
export function pendingNote(a) {
  if (!a.not_yet) return null;
  const was = a.before?.effective_from, old = a.before?.amended;
  return h("p", { class: "warn" }, h("b", { class: "badge" }, "시행 예정"), ` 아래는 ${day(a.effective_from)}부터 시행될 글입니다. 지금 시행 중인 글은 이 색인에 없습니다.`,
    was ? ` 전부터 있던 조문이며, 앞의 글(${day(was)} 시행)은 개정 이력에 있습니다.`
      : old && ` ${day(old)} 개정 표시가 있어, 지금 적용되는 앞의 글이 따로 있을 수 있습니다. 국가법령정보센터에서 확인하세요.`);
}
/** 헌법재판소가 위헌이나 헌법불합치로 결정한 부분이 남아 있다는 짧은 표시. 목록에 붙인다. */
export const reviewBadge = (kind) => kind && h("b", { class: "badge bad" }, kind);
/** 같은 표시를 까닭과 결정의 글까지. 조문 본문을 보이는 자리마다 본문보다 먼저 붙인다. */
export const reviewNote = (a) => a.reviews?.length > 0 && h("div", { class: "warn review", role: "note", "aria-label": "헌법재판소 결정" }, a.reviews.map((x) => {
  const name = `헌법재판소 ${day(x.date)} ${x.cases.join(", ")}`;
  return [h("p", {}, reviewBadge(x.label), " ", x.decision ? h("a", { href: caseHref(x.decision), on: { click: leaveSheet } }, name) : name),
    h("p", {}, x.says), h("p", { class: "snip" }, x.note), x.aside && h("p", { class: "snip" }, x.aside)];
}));
/** 조문 하나를 펼쳐 보일 때 글보다 먼저 알릴 것 모두. 조문 화면과 복습이 같이 쓴다. */
export const cautions = (a) => [
  a.repealed_on && h("p", { class: "warn" }, `이 법은 ${day(a.repealed_on)}에 폐지되었습니다.`),
  a.lapsed_on && h("p", { class: "meta" }, lapsedBadge(a.lapsed_on), ` ${day(a.lapsed_on)} 전까지 시행된 글입니다. 그 뒤의 판은 아직 수록하지 않았습니다.`),
  pendingNote(a), reviewNote(a)];
export const day = (iso) => (iso ? iso.slice(0, 10).split("-").map(Number).join(". ") + "." : "");
export const artHref = (law, sort, para) => `#/a/${encodeURIComponent(law)}/${sort}${para ? `/${para}` : ""}`;
export const caseHref = (c) => `#/case/${encodeURIComponent(c.court)}/${encodeURIComponent(c.case_no)}/${c.date}`;
export const caseRef = (c) => `p:${c.court}:${c.case_no}:${c.date}`;
export const readHref = (law, sort, range) => `#/read/${encodeURIComponent(law)}/${sort || 0}${range ? `/${range[0]}-${range[1]}` : ""}`;
/** 사용자가 고른 방식(한 조문씩, 이어 읽기)으로 조문을 연다. */
export const openHref = (law, sort, para) => (window.lexView.get("mode") === "read" && !para ? readHref(law, sort) : artHref(law, sort, para));
export const artRef = (law, sort) => `a:${law}:${sort}`;
