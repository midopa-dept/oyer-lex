import { h, svg, day, lapsedBadge, reviewBadge, openSide, setSideHome, split, leaveSheet, openHref, readHref } from "./dom.js";
import { get } from "./api.js";

// ── 법의 차례와 판례 밀도 지도 ─────────────────────────────────
// 조문마다 연결된 판례 수를 다섯 단계의 짙기로 그린다. 점수나 추천이 아니라 연결된 건수 그대로다.

const kept = new Map();                    // 차례는 법을 읽는 동안 되풀이해 쓴다

export async function tocOf(law) {
  if (!kept.has(law)) {
    const d = await get("/api/law", { name: law });
    if (kept.size > 5) kept.delete(kept.keys().next().value);
    kept.set(law, d);
  }
  return kept.get(law);
}

const within = (d, s) => d.items.filter((x) => x.sort >= s.from && x.sort <= s.to);

/** 조문 하나가 한 칸인 띠. 이웃한 같은 짙기는 한 네모로 묶어 조문이 천 개여도 가볍다. */
function strip(items, cls, onPick) {
  const bars = [];
  for (let i = 0; i < items.length;) {
    let j = i;
    while (j < items.length && items[j].heat === items[i].heat) j++;
    if (items[i].heat) bars.push(svg("rect", { x: i, y: 0, width: j - i, height: 1, class: `h${items[i].heat}` }));
    i = j;
  }
  const el = svg("svg", { class: cls, viewBox: `0 0 ${Math.max(1, items.length)} 1`, preserveAspectRatio: "none", "aria-hidden": "true" }, bars);
  if (onPick) el.addEventListener("click", (e) => {
    const box = el.getBoundingClientRect();
    onPick(items[Math.min(items.length - 1, Math.floor((e.clientX - box.left) / box.width * items.length))]);
  });
  return el;
}

const row = (law, x, at) => h("li", { class: x.title === "삭제" ? "gone" : null },
  h("a", { href: openHref(law, x.sort), "aria-current": x.sort === at ? "true" : null, on: { click: leaveSheet } },
    h("span", { class: "num" }, x.article), h("span", { class: "tname" }, x.title || "", x.review && " ", reviewBadge(x.review)),
    x.cases > 0 && h("span", { class: `dot h${x.heat}`, title: `연결된 판례 ${x.cases.toLocaleString()}건` }, x.cases.toLocaleString())));

/** 편 › 장 › 절 › 관을 겹쳐 접은 차례. 안쪽은 펼칠 때 그린다. */
export function tocTree(d, { at = null, open = false } = {}) {
  const roots = [], stack = [];
  for (const s of d.sections) {
    const node = { ...s, kids: [] };
    while (stack.length && (stack.at(-1).level >= s.level || s.from > stack.at(-1).to)) stack.pop();
    (stack.at(-1)?.kids || roots).push(node);
    stack.push(node);
  }
  if (!roots.length) return h("ul", { class: "toc" }, d.items.map((x) => row(d.law, x, at)));
  const loose = d.items.filter((x) => !roots.some((r) => x.sort >= r.from && x.sort <= r.to));
  const fold = (n) => {
    const here = at !== null && n.from <= at && at <= n.to;
    const mine = within(d, n);
    const box = h("div", { class: "fold-in" });
    const fill = () => {
      if (box.childNodes.length) return;
      const own = mine.filter((x) => !n.kids.some((k) => x.sort >= k.from && x.sort <= k.to));
      box.append(h("a", { class: "readall", href: readHref(d.law, 0, [n.from, n.to]), on: { click: leaveSheet } }, `${/^제\d+조/.test(n.label) ? "이 묶음" : `이 ${n.label.match(/^제\s*\d+\s*(편|장|절|관|목|항)/)?.[1] || "부분"}`} 연속 읽기`),
        ...(own.length ? [h("ul", { class: "toc" }, own.map((x) => row(d.law, x, at)))] : []), ...n.kids.map(fold));
    };
    const el = h("details", { class: "fold", open: open || here || roots.length === 1, on: { toggle: () => { if (el.open) fill(); } } },
      h("summary", {}, h("span", { class: "sname" }, n.label, " ", h("span", { class: "count" }, `${n.count}조`)), strip(mine, "strip")), box);
    if (el.open) fill();
    return el;
  };
  return h("div", { class: "tree" }, loose.length > 0 && h("ul", { class: "toc" }, loose.map((x) => row(d.law, x, at))), roots.map(fold));
}

/** 법 전체의 밀도 띠와, 판례가 가장 많이 연결된 조문. 띠를 누르면 그 자리의 조문을 연다. */
export function heatMap(d) {
  const top = d.items.filter((x) => x.cases > 0).sort((a, b) => b.cases - a.cases || a.sort - b.sort).slice(0, 6);
  if (!top.length) return null;
  return h("section", { class: "heat", "aria-label": "판례 밀도" }, strip(d.items, "strip big", (x) => { leaveSheet(); location.hash = openHref(d.law, x.sort).slice(1); }),
    h("p", { class: "meta" }, "연결된 판례가 많은 조문일수록 짙습니다. 가장 많은 조문은 ",
      top.map((x, i) => [i ? ", " : "", h("a", { href: openHref(d.law, x.sort), on: { click: leaveSheet } }, x.article), ` ${x.cases.toLocaleString()}건`]), "입니다."));
}

/** 새 판을 받지 못한 채 시행 기간이 지난 조문이 이 법에 있으면 알린다. */
export const lapsedNote = (d) => d.lapsed && h("p", { class: "meta" }, lapsedBadge(d.lapsed.on),
  ` 조문 ${d.lapsed.count.toLocaleString()}개는 ${day(d.lapsed.on)} 전까지 시행된 글입니다. 그 뒤의 판은 아직 수록하지 않았습니다.`);

export function openToc(d, at) {
  const el = openSide(`${d.law} 차례`, lapsedNote(d), heatMap(d), h("p", {}, h("a", { class: "btn", href: readHref(d.law), on: { click: leaveSheet } }, "전체 연속 읽기")), tocTree(d, { at }));
  const now = [...el.querySelectorAll('[aria-current="true"]')].at(-1);
  if (now) el.scrollTop += now.getBoundingClientRect().top - el.getBoundingClientRect().top - el.clientHeight / 3;
  return el;
}

/** 넓은 화면이면 오른쪽 칸의 기본 내용을 이 법의 차례로 둔다. */
export async function sideToc(law, at, alive) {
  if (!split()) return setSideHome(async () => { const d = await tocOf(law); if (alive() && split()) setSideHome(() => openToc(d, at())); });
  try {
    const d = await tocOf(law);
    if (alive()) setSideHome(() => openToc(d, at()));
  } catch { /* 차례가 없어도 조문은 읽을 수 있다 */ }
}
