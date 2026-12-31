import { $, h, icon, show, quiet, fail, toast, split, lapsedBadge, reviewNote, day, artHref, readHref, artRef } from "./dom.js";
import { get, send } from "./api.js";
import { textBox, noteBox, facts, reading, veiled, setVeil } from "./statute.js";
import { tocOf, openToc, sideToc } from "./toc.js";

// ── 이어 읽기 ───────────────────────────────────────────────
// 종이 법전처럼 조문을 끊지 않고 읽는다. 스무 조씩 받아 위아래로 붙이고, 읽던 조문을 기기에 적어 둔다.

const STEP = 20;
const AHEAD = 1400;                      // 끝에 닿기 이만큼(px) 전에 다음 조각을 부른다
let now = null;

const store = {
  get(k) { try { return localStorage.getItem(k); } catch { return null; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch { /* 저장이 막힌 창 */ } },
};
const placeKey = (v) => `pos:${v.law}${v.range ? `:${v.range[0]}-${v.range[1]}` : ""}`;

/** 가장 최근에 이어 읽던 자리. 첫 화면에서 쓴다. */
export function lastRead() {
  try {
    const p = JSON.parse(store.get("pos-last"));
    return p && typeof p.law === "string" && Number.isInteger(p.sort) && typeof p.article === "string" ? p : null;
  } catch { return null; }
}

/** 화면에 붙인 뒤 불러야 하는 함수를 돌려준다. 그때 읽던 자리로 옮기고 살피기를 시작한다. */
export async function readView(main, law, at, range, alive) {
  const [, from, to] = /^(\d{1,9})-(\d{1,9})$/.exec(range || "") || [];
  const v = { law, range: from ? [Number(from), Number(to)] : null, blocks: new Map(), next: null, prev: null, cur: null, busy: { up: false, down: false }, timer: 0, eyes: [] };
  const [saved, off] = (store.get(placeKey(v)) || "").split(":").map(Number);
  const resumed = !at && saved > 0;
  v.lo = v.range?.[0] ?? 0;
  v.hi = v.range?.[1] ?? 999999999;
  v.start = Math.min(v.hi, Math.max(v.lo, at || saved || v.lo));
  v.offset = (at ? at === saved : resumed) ? off || 0 : 0;
  const url = `/api/law/${encodeURIComponent(law)}/stream`;
  v.ask = (p) => get(url, { limit: STEP, from_sort: v.lo, to_sort: v.hi, ...p });
  let [toc, first] = await Promise.all([tocOf(law), v.ask({ from_sort: v.start })]);
  // 찾는 조문이 이어 읽는 글에 없으면 까닭을 적고 이웃한 조문에서 연다. 말없이 다른 조문을 보이지 않는다
  const want = at || (saved > 0 ? saved : 0);
  const gone = want > 0 && first.items[0]?.sort !== want ? await missing(law, want) : null;
  if (gone) v.offset = 0;
  const past = !first.items.length;                            // 끝을 넘은 번호면 마지막 조문에서 연다
  if (past) first = await v.ask({ back: 1 });
  const open = first.items.at(past ? -1 : 0)?.sort;
  if (!alive()) return null;
  v.toc = toc;
  document.title = `${law} 연속 통독`;
  v.list = h("div", { class: "stream" });
  v.top = h("div", { class: "edge" });
  v.end = h("div", { class: "edge" });
  v.crumb = h("button", { type: "button", class: "crumb-path", "aria-label": "차례 열기", on: { click: () => openToc(v.toc, v.cur?.sort) } });
  const part = v.range && toc.sections.find((s) => s.from === v.range[0] && s.to === v.range[1]);
  show(main, h("article", { class: "reader read", "aria-label": `${law} 연속 통독` },
    h("div", { class: "crumb" }, v.crumb, jumpBox(v), h("a", { class: "mode", href: artHref(law, v.start), on: { click: (e) => {
      window.lexView.set("mode", "one");
      e.currentTarget.setAttribute("href", artHref(law, v.cur?.sort || v.start));
    } } }, "한 조문씩")),
    v.range && h("p", { class: "meta" }, `${part?.label || "고른 범위"}만 읽고 있습니다. `, h("a", { href: readHref(law, v.start) }, "전체 연속 읽기")),
    v.top, v.list, v.end));
  fill(v, first);
  // 알림은 여는 조문 바로 위에 끼운다. 위로 조각이 더 붙어도 그 자리를 지킨다
  const sign = gone && h("p", { class: "warn", role: "status" }, gone.text, " ", gone.pending && h("a", { href: artHref(law, want) }, `${gone.name} 보기`));
  if (sign) v.list.insertBefore(sign, v.blocks.get(open)?.el ?? null);
  now = v;
  return () => {
    settle(v, open, v.offset, sign);
    watch(v);
    sideToc(law, () => v.cur?.sort, () => now === v);
    if (resumed && !gone) toast(`읽던 ${v.cur?.article || "곳"}부터 엽니다.`, { label: "처음부터", run: () => jump(v, v.lo) });
  };
}

/** 연속 통독에 없는 조문. 시행 전이면 시행일을, 아니면 없다는 것을 적는다. */
async function missing(law, sort) {
  const name = sort < 100 ? "전문" : `제${Math.floor(sort / 100)}조${sort % 100 ? `의${sort % 100}` : ""}`;
  const a = await get("/api/article", { law, sort }).catch(() => null);
  const pending = !!a?.not_yet;
  return { name, pending, text: pending ? `${name}는 아직 시행 전이라 연속 통독에 없습니다. ${day(a.effective_from)}부터 시행합니다.`
    : a ? `${name}는 고른 범위에 없습니다.` : `${name}는 시행 중인 조문에 없습니다. 가까운 조문에서 엽니다.` };
}

export function leaveRead() {
  if (!now) return;
  save(now, false);
  clearTimeout(now.timer);
  for (const x of now.eyes) x.disconnect();
  removeEventListener("scroll", onScroll);
  removeEventListener("resize", onResize);
  now = null;
}

function fill(v, r) {
  v.list.replaceChildren();
  v.blocks.clear();
  append(v, r.items);
  v.next = r.next;
  v.prev = r.items.length && r.items[0].sort > v.lo ? r.items[0].sort - 1 : null;
  edges(v);
}

function append(v, items, before = false) {
  const els = items.map((a) => block(v, a));
  if (before) v.list.prepend(...els); else v.list.append(...els);
  for (const el of els) v.eyes[0]?.observe(el);
}

function block(v, a) {
  const note = h("div", {});
  const openNote = () => { if (!note.childNodes.length) note.append(noteBox(artRef(a.law, a.sort), a.mine.note)); };
  if (a.mine.note || store.get(`draft:${artRef(a.law, a.sort)}`) !== null) openNote();
  const el = h("section", { class: `art${a.deleted ? " gone" : ""}`, data: { sort: a.sort }, "aria-label": `${a.article}${a.title ? ` ${a.title}` : ""}` },
    a.heads.map((x) => h("h2", { class: `sec-head s${Math.min(4, x.level)}` }, x.label)),
    h("h3", { class: "art-head" }, h("a", { href: artHref(a.law, a.sort) }, h("span", { class: "num" }, a.article), a.title && h("span", { class: "name" }, a.title)), " ", lapsedBadge(a.lapsed_on)),
    reviewNote(a), textBox(a), !a.deleted && h("div", { class: "under" }, facts(a), h("button", { type: "button", class: "chip quiet-chip", on: { click: openNote } }, "메모")), note);
  v.blocks.set(a.sort, { el, a });
  return el;
}

function edges(v) {
  show(v.top);
  show(v.end, v.next === null && quiet(v.range ? "고른 범위의 끝입니다." : "이 법의 마지막 조문입니다."));
}

async function grow(v, side) {
  const at = side === "up" ? v.prev : v.next;
  if (at === null || v.busy[side]) return;
  const turn = v.turn;
  v.busy[side] = true;
  try {
    const r = await v.ask(side === "up" ? { to_sort: at, back: 1 } : { from_sort: at });
    if (now !== v || turn !== v.turn) return;              // 그사이 다른 조문으로 뛰었다
    if (side === "up") {
      const tall = v.list.offsetHeight;                   // 위에 붙인 만큼 내려 읽던 줄을 제자리에 둔다
      append(v, r.items, true);
      scrollBy(0, v.list.offsetHeight - tall);
      v.prev = r.prev;
    } else {
      append(v, r.items);
      v.next = r.next;
    }
    edges(v);
  } catch (e) {
    if (now === v) show(side === "up" ? v.top : v.end, fail(e, () => { edges(v); grow(v, side); }));
    return;
  } finally { v.busy[side] = false; }
  requestAnimationFrame(() => near(v));
}

/** 살피는 눈은 경계를 넘을 때만 알린다. 붙인 조각이 짧아 끝이 아직 가까우면 한 번 더 부른다. */
function near(v) {
  if (now !== v) return;
  if (v.end.getBoundingClientRect().top < innerHeight + AHEAD) grow(v, "down");
  if (v.top.getBoundingClientRect().bottom > -AHEAD) grow(v, "up");
}

const headLine = (v) => v.crumb.parentElement.getBoundingClientRect().bottom;

function settle(v, sort, offset = 0, sign = null) {
  const b = v.blocks.get(sort);
  if (!b) return;
  scrollTo(0, 0);
  const head = v.crumb.parentElement.offsetHeight + document.querySelector(".top").offsetHeight;
  const first = v.prev === null && v.blocks.keys().next().value === sort && !offset;
  if (!first) scrollTo(0, (sign || b.el).getBoundingClientRect().top + scrollY - head - (sign ? 18 : 6) + offset);
  turnTo(v, b.a);
}

function watch(v) {
  for (const x of v.eyes) x.disconnect();
  const line = Math.round(document.querySelector(".top").offsetHeight + v.crumb.parentElement.offsetHeight);
  const seen = new Set();
  // 머리줄 바로 아래의 가는 띠에 걸린 조문이 지금 읽는 조문이다
  const spy = new IntersectionObserver((list) => {
    for (const x of list) if (x.isIntersecting) seen.add(x.target); else seen.delete(x.target);
    const el = [...seen].filter((x) => x.isConnected).sort((a, b) => a.dataset.sort - b.dataset.sort).at(-1);
    if (el) turnTo(v, v.blocks.get(Number(el.dataset.sort))?.a);
  }, { rootMargin: `-${line}px 0px -${Math.max(0, innerHeight - line - 28)}px 0px` });
  const more = new IntersectionObserver((list) => { if (list.some((x) => x.isIntersecting)) near(v); }, { rootMargin: `${AHEAD}px 0px` });
  v.eyes = [spy, more];
  for (const { el } of v.blocks.values()) spy.observe(el);
  more.observe(v.top);
  more.observe(v.end);
  addEventListener("scroll", onScroll, { passive: true });
  addEventListener("resize", onResize);
}

function onScroll() {
  if (!now) return;
  clearTimeout(now.timer);
  now.timer = setTimeout(() => now && save(now), 350);
}
function onResize() { if (now) watch(now); }

/** 지금 읽는 조문이 바뀌면 머리줄, 도구 줄, 차례의 표시를 옮긴다. */
function turnTo(v, a) {
  if (!a || v.cur === a) return;
  v.cur = a;
  show(v.crumb, a.place && h("span", { class: "crumb-place" }, a.place), h("b", {}, a.article));
  tools(v);
  if ($("sheet").dataset.side === "home") {
    const links = [...$("sheet").querySelectorAll(".toc a")];
    for (const x of links) if (x.getAttribute("aria-current")) x.removeAttribute("aria-current");
    const tail = `/${a.sort}`;
    const here = links.find((x) => x.getAttribute("href").endsWith(tail) && x.querySelector(".num"));
    if (!here) { openHome(v); return; }
    here.setAttribute("aria-current", "true");
    const pane = $("sheet"), y = here.getBoundingClientRect(), box = pane.getBoundingClientRect();
    if (y.top < box.top + 60 || y.bottom > box.bottom) pane.scrollTop += y.top - box.top - box.height / 3;
  }
}

/** 접힌 장으로 넘어갔으면 차례를 그 장이 펼쳐진 꼴로 다시 그린다. */
function openHome(v) { sideToc(v.law, () => v.cur?.sort, () => now === v); }

function save(v, address = true) {
  if (!v.cur) return;
  const el = v.blocks.get(v.cur.sort)?.el;
  if (!el?.isConnected) return;
  const off = Math.max(0, Math.round(headLine(v) + 6 - el.getBoundingClientRect().top));
  store.set(placeKey(v), `${v.cur.sort}:${off}`);
  store.set("pos-last", JSON.stringify({ law: v.law, sort: v.cur.sort, article: v.cur.article }));
  // 뒤로 왔을 때와 새로 고쳤을 때도 읽던 조문에서 열린다
  if (address && location.hash.startsWith("#/read/")) history.replaceState(null, "", readHref(v.law, v.cur.sort, v.range));
}

async function jump(v, sort) {
  v.turn = (v.turn || 0) + 1;
  if (v.blocks.has(sort)) return settle(v, sort);
  try {
    const turn = v.turn;
    const r = await v.ask({ from_sort: Math.max(v.lo, sort) });
    if (now !== v || turn !== v.turn) return;
    const gone = sort > v.lo && r.items[0]?.sort !== sort ? await missing(v.law, sort) : null;
    if (now !== v || turn !== v.turn) return;
    const look = gone?.pending ? { label: "한 조문으로 보기", run: () => { location.hash = artHref(v.law, sort).slice(1); } } : null;
    if (!r.items.length) { toast(gone?.pending ? gone.text : "그 뒤에는 조문이 없습니다.", look); return; }
    fill(v, r);
    settle(v, r.items[0].sort);
    if (gone) toast(gone.pending ? gone.text : `그 번호의 조문이 없어 ${r.items[0].article}로 갑니다.`, look);
  } catch (e) { toast(e.message); }
}

function jumpBox(v) {
  const input = h("input", { type: "text", inputmode: "numeric", id: "jump", placeholder: "조문 번호", maxlength: "9", autocomplete: "off", "aria-label": "조문 번호로 이동" });
  return h("form", { class: "jump", on: { submit: (e) => {
    e.preventDefault();
    const m = /^\s*제?\s*(\d{1,4})\s*조?\s*(?:(?:의|-)\s*(\d{1,2}))?\s*$/.exec(input.value);
    if (!m) { toast("‘750’이나 ‘335의3’처럼 적어 주세요."); return; }
    input.value = "";
    input.blur();
    jump(v, Number(m[1]) * 100 + Number(m[2] || 0));
  } } }, input);
}

function tools(v) {
  const bar = $("tools");
  if (bar.dataset.pick) return;                           // 글자를 고르는 동안에는 표시 단추를 둔다
  bar.hidden = false;
  bar.setAttribute("aria-label", "연속 통독 도구");
  const btn = (name, label, run, on) => h("button", { type: "button", "aria-pressed": on === undefined ? null : String(on), class: name === "book" ? "narrow" : null, on: { click: run } }, icon(name), h("span", {}, label));
  const paint = () => {
    const a = v.cur;
    show(bar, !split() && btn("list", "차례", () => openToc(v.toc, a.sort)),
      btn("veil", "가리기", () => {
        const el = v.blocks.get(a.sort).el, y = el.getBoundingClientRect().top;
        setVeil(!veiled());
        for (const b of v.blocks.values()) b.a.redraw();
        scrollBy(0, el.getBoundingClientRect().top - y);
        paint();
      }, veiled()),
      btn("mark", "북마크", async () => {
        try { a.mine.bookmarked = (await send("PUT", "/api/bookmark", { ref: artRef(a.law, a.sort), on: !a.mine.bookmarked })).bookmarked; paint(); toast(`${a.article} 북마크를 ${a.mine.bookmarked ? "달았습니다" : "뗐습니다"}.`); } catch (e) { toast(e.message); }
      }, a.mine.bookmarked),
      btn("turn", a.mine.review ? "복습 중" : "복습 넣기", async () => {
        if (a.mine.review) { toast("이미 복습에 들어 있습니다."); return; }
        try { a.mine.review = (await send("PUT", "/api/review-item", { ref: artRef(a.law, a.sort), reason: "주의" })).review; paint(); toast(`${a.article}가 내일부터 복습에 나옵니다.`); } catch (e) { toast(e.message); }
      }, !!a.mine.review),
      btn("book", "한 조문씩", () => { window.lexView.set("mode", "one"); location.hash = artHref(a.law, a.sort).slice(1); }));
  };
  reading(v.cur, paint);
  paint();
}
