import { $, h, icon, show, quiet, fail, toast, openSide, day, caseHref, caseRef } from "./dom.js";
import { get, send } from "./api.js";
import { pieces, peek, noteBox, oxItems } from "./statute.js";
import { caseBadges, resultBadge } from "./cases.js";

const STEP = 60;                 // 한 번에 그리는 문단 수. 긴 결정은 1,300문단이 넘는다
const HEAD = 88;                 // 위에 붙어 있는 찾기 줄에 가리지 않을 높이
const ZONES = { lower: "원심 판단", fine: "대법원: 원심 수긍", wrong: "대법원: 원심 잘못" };
const OPEN = /^(판시사항|판결요지|결정요지|전\s?문|이\s?유|주\s?문)/;
const kept = new Map();          // 주소 → 펼쳐 둔 상태. 뒤로 왔을 때 읽던 화면을 그대로 되살린다
let now = null;                  // 지금 읽는 판례

// ── 강조 켜고 끄기 ───────────────────────────────────────────

const store = {
  get(k) { try { return localStorage.getItem(k); } catch { return null; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch { /* 저장이 막힌 창 */ } },
};
/** 핵심 대목(key)과 신호어(sign). 색만 바꾸고 글자는 건드리지 않는다. */
export const emphasis = {
  key: store.get("lit-key") !== "0",
  sign: store.get("lit-sign") !== "0",
  get on() { return this.key || this.sign; },
  set(name, on) { this[name] = on; store.set(`lit-${name}`, on ? "1" : "0"); paintEmphasis(); },
  flip() {
    const on = !this.on;
    this.set("key", on);
    this.set("sign", on);
  },
};

function paintEmphasis() {
  if (!now) return;
  if (!emphasis.on) now.el.querySelector(".here")?.classList.remove("here");
  steady(() => {
    now.el.classList.toggle("lit-key", emphasis.key);
    now.el.classList.toggle("lit-sign", emphasis.sign);
  });
  now.paint();
}

/** 글이 밀려도 읽던 문단은 제자리에 둔다. */
function steady(change) {
  const p = topPara();
  const y = p?.getBoundingClientRect().top;
  change();
  if (p?.isConnected) scrollBy(0, p.getBoundingClientRect().top - y);
}

function topPara() {
  const x = Math.min(innerWidth, document.body.getBoundingClientRect().right) - 40;
  for (let y = HEAD; y < innerHeight * 0.7; y += 24) {
    const p = document.elementFromPoint(x, y)?.closest(".case .ptext[data-p]");
    if (p) return p;
  }
  return null;
}

// ── 전문 ───────────────────────────────────────────────────

export async function caseView(main, court, no, date, alive, back) {
  const d = await get("/api/decision", { court, no, date });
  if (!alive()) return;
  const ref = caseRef(d);
  send("POST", "/api/history", { ref }).catch(() => {});
  document.title = d.case_no;
  const was = back ? kept.get(location.hash) : null;
  const secs = d.sections.map((s, i) => section(s, i, was?.secs[i]));
  const view = { d, ref, secs, hash: location.hash, veil: false, stop: -1, stopY: null, saved: "", timer: 0, paint() {} };
  view.stops = d.sections.flatMap((s, sec) => s.paras.flatMap((p, k) => (p.keys || []).filter((x, i, all) => all[i - 1]?.u !== x.u).map((x) => ({ sec, p: k, s: x.s }))));
  view.cited = d.cited_by?.total + d.cited_by?.hidden + d.cited_by?.earlier > 0 ? citedBy(d, was?.cited) : null;
  const opinions = secs.filter((s) => s.data.kind === "opinion");
  const spot = was && !was.spot ? null : findSpot(d);       // 뒤로 왔을 때 없던 단추가 생기면 글이 밀린다
  view.el = h("article", { class: `reader case${emphasis.key ? " lit-key" : ""}${emphasis.sign ? " lit-sign" : ""}`, "aria-labelledby": "ctitle" },
    h("p", { class: "meta" }, caseBadges(d), d.gazette_ref && h("span", {}, d.gazette_ref), d.dtype && h("span", {}, d.dtype), resultBadge(d.result)),
    h("h1", { id: "ctitle" }, h("span", { class: "num" }, d.case_no), d.name && h("span", { class: "name" }, d.name)),
    changedBox(d),
    d.missing_body && h("p", { class: "warn" }, d.archive_missing
      ? "판결문 전문은 원본 DB(legal_archive.db)를 함께 두어야 보입니다."
      : "원본 DB에서 이 판례의 본문을 찾지 못했습니다. 색인을 다시 만들어야 합니다."),
    spot && h("button", { type: "button", class: "btn resume", on: { click: () => jump(spot.sec, spot.p) } }, h("b", {}, "읽던 곳부터"), h("span", { class: "snip one" }, d.mine.reading.quote)),
    opinions.length > 0 && h("nav", { class: "ops", "aria-label": "의견" }, secs.filter((s) => s.data.title).map((s) =>
      h("button", { type: "button", class: "btn", on: { click: () => jump(s.i, 0) } }, titleOf(s.data)))),
    d.changes?.length > 0 && h("details", { class: "fold" }, h("summary", {}, "이 판결이 바꾼 판례 ", h("span", { class: "count" }, `${d.changes.length}건`)),
      h("ul", { class: "cases" }, d.changes.map((c) => h("li", {}, c.court
        ? h("a", { class: "row-link", href: caseHref(c), on: { click: (e) => { e.preventDefault(); peek({ type: "case", ...c }); } } }, h("span", { class: "meta" }, `${c.court} ${day(c.date)}`), h("strong", {}, c.case_no), h("span", { class: "cname" }, c.maybe ? `${c.how}, 번호가 같은 다른 판결일 수 있음` : c.how))
        : h("p", {}, h("strong", {}, c.case_no), h("span", { class: "cname" }, `${c.how}, 색인에 없음`)))))),
    view.cited?.el,
    noteBox(ref, d.mine.note),
    d.ox?.length > 0 && oxBox(d, secs),
    secs.map((s) => s.el),
    h("p", { class: "source" }, credit(d), d.source_url && /^https:\/\/www\.law\.go\.kr\//.test(d.source_url)
      && h("a", { href: d.source_url, rel: "noreferrer noopener", target: "_blank" }, "원문 열기")));
  show(main, view.el);
  view.spot = !!spot;
  now = view;
  dock(view);
}

/** 판결문이 온 곳과 조건. 헌법재판소 결정의 수집본은 CC BY 4.0 이라 이름과 고친 것을 밝힌다. 바깥 주소는 화면 파일에 두지 않고 DATA_LICENSE.md 에 적는다. */
export function credit(d) {
  const from = d.court === "헌법재판소" ? "Hugging Face 의 mosshoon/korean-constitutional-decisions(CC BY 4.0)" : "GitHub 의 legalize-kr/precedent-kr";
  return `자료: 국가법령정보센터. 공개한 자료는 대부분 ${from}에서 왔습니다. 글은 그대로 두고 구간만 나눠 보입니다. 주소와 조건은 DATA_LICENSE.md 에 있습니다. `;
}

/** 오른쪽 칸에 펼치는 전문. 도구 줄과 읽던 자리는 가운데 화면의 것을 그대로 둔다. */
export function rulingBody(d) {
  const secs = d.sections.map((s, i) => section(s, i));
  return h("article", { class: `reader case${emphasis.key ? " lit-key" : ""}${emphasis.sign ? " lit-sign" : ""}` },
    h("p", { class: "meta" }, caseBadges(d), resultBadge(d.result)), d.name && h("p", { class: "ptitle" }, d.name), changedBox(d),
    d.missing_body && h("p", { class: "warn" }, "판결문 전문은 원본 DB(legal_archive.db)를 함께 두어야 보입니다."),
    secs.some((s) => s.data.kind === "opinion") && h("nav", { class: "ops", "aria-label": "의견" }, secs.filter((s) => s.data.title).map((s) =>
      h("button", { type: "button", class: "btn", on: { click: () => { s.reveal(0); s.el.scrollIntoView({ block: "start" }); } } }, titleOf(s.data)))),
    secs.map((s) => s.el), h("p", { class: "source" }, credit(d)));
}

/** 지금 읽는 판례의 목차. 넓은 화면의 오른쪽 칸에 둔다. */
export const showContents = () => { if (now) contents(now); };

// 답이 본문에 적혀 있으므로 푸는 동안 본문을 접어 둔다
function oxBox(d, secs) {
  return h("details", { class: "fold", on: { toggle: (e) => { for (const s of secs) s.el.hidden = e.currentTarget.open; } } },
    h("summary", {}, `O/X ${d.ox.length}문제`), oxItems(d.ox),
    h("p", { class: "meta" }, "선고 당시의 판시를 묻습니다. 이 상자를 접으면 본문이 다시 보입니다."));
}

/** 화면을 떠날 때 부른다. 펼친 상태와 읽던 자리를 남긴다. */
export function leaveCase() {
  if (!now) return;
  clearTimeout(now.timer);
  if (now.timer) savePlace();
  kept.set(now.hash, { secs: now.secs.map((s) => ({ open: s.el.open, shown: s.shown() })), cited: now.cited?.state(), spot: now.spot });
  now = null;
}

/** 같은 이름의 의견이 여럿이라 쓴 사람을 붙여 구별한다. */
function titleOf(s) {
  const who = (s.authors || "").split(/,\s*/).filter(Boolean);
  return who.length ? `${s.title} (${who[0]}${who.length > 1 ? " 등" : ""})` : s.title;
}

function changedBox(d) {
  return d.changed_by.length > 0 && h("div", { class: "warn" },
    h("p", {}, "아래 판결이 이 판례를 바꾼 것으로 읽힙니다. 어느 범위에서 바꾸었는지는 원문을 확인하세요."),
    d.changed_by.map((x) => h("p", {}, h("a", { href: caseHref(x) }, `${x.court} ${day(x.date)} ${x.case_no}`), x.en_banc ? " 전합" : "", ` (${x.how}${x.maybe ? ", 번호가 같은 다른 판결일 수 있음" : ""})`,
      x.note && !/\((?:변경|폐기)\),?$/.test(x.note) && h("span", { class: "snip" }, x.note))));
}

function section(s, i, was) {
  const box = h("div", {});
  let at = 0, veil = false;
  const more = h("button", { type: "button", class: "btn", on: { click: () => grow(at + STEP) } });
  const line = (p, k) => h("p", { class: "ptext", data: { p: k, sec: i } }, pieces(p.text, { refs: p.refs, veils: veil ? p.veils : [], keys: p.keys, signs: p.signs,
    zones: p.zones?.map((z) => ({ ...z, label: ZONES[z.k] })), onRef: (r) => peek(r) }));
  const grow = (to) => {
    const end = Math.min(s.paras.length, Math.max(to, at));
    for (; at < end; at++) more.before(line(s.paras[at], at));
    more.hidden = at >= s.paras.length;
    more.textContent = `이어서 읽기 (남은 문단 ${s.paras.length - at}개)`;
  };
  box.append(more);
  const first = was ? was.open : s.kind ? s.kind !== "opinion" : OPEN.test(s.head) || !s.head;
  const el = h("details", { class: "fold", open: first, on: { toggle: () => { if (el.open && !at) grow(STEP); } } },
    h("summary", {}, s.kind === "opinion" ? titleOf(s) : s.head || "본문", s.kind !== "opinion" && s.title && h("span", { class: "count" }, s.title),
      s.kind === "opinion" && h("span", { class: "count" }, `${s.paras.length}문단`)),
    s.authors && h("p", { class: "meta" }, s.authors), box);
  if (first) grow(was?.shown || STEP);
  return {
    el, i, data: s, shown: () => at,
    /** 접혀 있거나 아직 안 그린 문단도 펼쳐서 돌려준다. */
    reveal(p) { el.open = true; if (at <= p) grow(Math.max(p + 12, STEP)); return box.querySelector(`[data-p="${p}"]`); },
    cover(on) { veil = on; for (const old of box.querySelectorAll(".ptext")) old.replaceWith(line(s.paras[old.dataset.p], Number(old.dataset.p))); },
  };
}

function jump(sec, p, s) {
  const el = now?.secs[sec]?.reveal(p);
  if (!el) return;
  now.el.querySelector(".here")?.classList.remove("here");
  el.classList.add("here");
  const at = (s && el.querySelector(`[data-at="${s}"]`)) || el;
  const head = p === 0 && !s && now.secs[sec].el;      // 첫 문단이면 제목 줄부터 보인다
  scrollTo(0, (head || at).getBoundingClientRect().top + scrollY - (at === el ? HEAD : HEAD + 48));
}

// ── 도구 줄 ─────────────────────────────────────────────────

function dock(v) {
  const bar = $("tools");
  bar.hidden = false;
  bar.setAttribute("aria-label", "판례 도구");
  const btn = (name, label, run, on, say) => h("button", { type: "button", "aria-pressed": on === undefined ? null : String(on), "aria-label": say, on: { click: run } }, icon(name), h("span", {}, label));
  const covers = v.secs.filter((s) => s.data.paras.some((p) => p.veils?.length));
  v.paint = () => {
    const n = v.stops.length;
    const key = btn("jump", n ? (v.stop < 0 ? `핵심 ${n}` : `핵심 ${v.stop + 1}/${n}`) : "핵심 없음", () => nextKey(v), undefined,
      n ? `요지와 같은 대목으로 이동. 모두 ${n}곳${v.stop < 0 ? "" : `, 지금 ${v.stop + 1}번째`}` : "이유에서 요지와 같은 대목을 찾지 못했습니다");
    key.disabled = !n;
    show(bar, btn("list", "목차", () => contents(v)), key,
      btn("veil", "가리기", () => {
        if (!covers.length) { toast("가릴 결론이 없습니다. 판시사항이나 요지가 있는 판례에서 씁니다."); return; }
        v.veil = !v.veil;
        steady(() => covers.forEach((s) => s.cover(v.veil)));
        v.paint();
        const top = covers[0].el.getBoundingClientRect();
        const away = top.bottom < HEAD || top.top > innerHeight;
        if (v.veil) toast("판시사항의 적극·소극과 요지의 맺는 말을 가렸습니다.", away ? { label: "보러 가기", run: () => jump(covers[0].i, 0) } : null);
      }, v.veil),
      btn("lit", "강조", () => emphasis.flip(), emphasis.on),
      btn("mark", "북마크", async () => {
        try { v.d.mine.bookmarked = (await send("PUT", "/api/bookmark", { ref: v.ref, on: !v.d.mine.bookmarked })).bookmarked; v.paint(); } catch (e) { toast(e.message); }
      }, v.d.mine.bookmarked));
  };
  v.paint();
}

/** 누를 때마다 다음 대목으로. 그사이 화면을 옮겼으면 지금 자리 다음 것부터. */
function nextKey(v) {
  if (v.stopY !== null && Math.abs(scrollY - v.stopY) < 160) v.stop = (v.stop + 1) % v.stops.length;
  else {
    const p = topPara();
    const [sec, k] = p ? [Number(p.dataset.sec), Number(p.dataset.p)] : [-1, 0];
    const i = v.stops.findIndex((x) => x.sec > sec || (x.sec === sec && x.p >= k));
    v.stop = Math.max(0, i);
  }
  const x = v.stops[v.stop];
  jump(x.sec, x.p, x.s);
  v.stopY = scrollY;
  v.paint();
}

function contents(v) {
  const rows = [];
  v.secs.forEach((s) => {
    const { kind, head, title } = s.data;
    const mine = (v.d.outline || []).filter((x) => x.sec === s.i);
    if (["issue", "holding", "order", "reason"].includes(kind)) rows.push({ lv: 0, label: title ? `${head} (${title})` : head, sec: s.i, p: 0 });
    for (const x of mine) rows.push(x.t === "opinion" ? { ...x, label: titleOf(s.data) } : kind === "reason" ? { ...x, lv: x.lv + 1 } : x);
  });
  const p = topPara();
  const at = p ? rows.findLastIndex((x) => x.sec < p.dataset.sec || (x.sec === Number(p.dataset.sec) && x.p <= Number(p.dataset.p))) : -1;
  const zone = (k) => ZONES[k] && h("b", { class: `zone z-${k}` }, ZONES[k]);
  const d = openSide("목차", rows.length ? h("ul", { class: "toc outline" }, rows.map((x, i) => h("li", {},
    h("button", { type: "button", class: `lv${Math.min(4, x.lv)}`, "aria-current": i === at ? "true" : null, on: { click: () => { if (!d.dataset.side) d.close(); jump(x.sec, x.p, x.s); } } },
      zone(x.zone || x.t), h("span", {}, x.label))))) : quiet("번호가 붙은 제목이 없는 판례입니다."),
    rows.some((x) => ZONES[x.zone || x.t]) && h("p", { class: "meta" }, "원심 판단과 대법원의 평가는 ‘원심은 …라고 판단하였다’ 같은 말투로 찾은 자리입니다. 빠지거나 틀릴 수 있습니다."));
  d.querySelector('[aria-current="true"]')?.scrollIntoView({ block: "center" });
}

// ── 이 판례를 인용한 후속 판례 ─────────────────────────────────

function citedBy(d, was) {
  const list = h("ul", { class: "cases" }), foot = h("div", {}), box = h("div", {});
  let order = was?.order || "weight", items = [], next = 0, { hidden, earlier } = d.cited_by, turn = 0;
  const place = { court: d.court, no: d.case_no, date: d.date };
  const paint = () => show(foot, next !== null && next !== undefined && h("button", { type: "button", class: "btn", on: { click: more } }, `더 보기 (남은 ${d.cited_by.total - items.length}건)`),
    hidden > 0 && h("p", { class: "meta" }, `출처 표시를 확인하지 못한 사본 ${hidden}건은 뺐습니다.`),
    earlier > 0 && h("p", { class: "meta" }, `이 판례보다 먼저 선고된 ${earlier}건은 후속 판례가 아니어서 뺐습니다.`));
  const more = async () => {
    const mine = ++turn;
    show(foot, quiet("판례를 읽고 있습니다."));
    try {
      const r = await get("/api/cited-by", { ...place, order, start: next });
      if (mine !== turn) return;
      items.push(...r.items);
      ({ next, hidden, earlier } = r);
      for (const c of r.items) list.append(citingItem(c));
      paint();
    } catch (e) { if (mine === turn) show(foot, fail(e, more)); }
  };
  const pick = (val, text) => {
    const id = `cited-${val}`;
    return h("span", {}, h("input", { type: "radio", name: "cited", id, checked: order === val, on: { change: () => { order = val; items = []; next = 0; list.replaceChildren(); more(); } } }), h("label", { for: id }, text));
  };
  const none = !d.cited_by.total;          // 보일 후속 판례는 없고 뺀 것만 있으면 안내만 둔다
  show(box, !none && h("fieldset", { class: "pick" }, h("legend", { class: "vh" }, "순서"), pick("weight", "중요한 것부터"), pick("new", "최근 것부터")), list, foot);
  if (none) {
    next = null;
    paint();
  } else if (was?.items.length) {
    ({ items, next } = was);
    for (const c of items) list.append(citingItem(c));
    paint();
  }
  const el = h("details", { class: "fold", open: was?.open, on: { toggle: () => { if (el.open && !none && !items.length) { next = 0; more(); } } } },
    h("summary", {}, "이 판례를 인용한 후속 판례 ", h("span", { class: "count" }, `${d.cited_by.total.toLocaleString()}건`)), box);
  return { el, state: () => ({ order, items, next, open: el.open }) };
}

function citingItem(c) {
  const side = c.opinion && !["법정의견", "다수의견"].includes(c.opinion);
  return h("li", {}, h("details", {},
    h("summary", {}, h("span", { class: "meta" }, caseBadges(c), c.how && h("b", { class: "badge bad" }, `이 판례를 ${c.how}`), side && h("b", { class: "badge" }, `${c.opinion}에서 인용`), c.maybe && h("b", { class: "badge" }, "번호가 같은 다른 판결일 수 있음")),
      h("strong", {}, c.case_no), c.name && h("span", { class: "cname" }, c.name), c.said && h("span", { class: "snip two" }, c.said)),
    h("div", { class: "case-body" },
      c.said ? h("blockquote", {}, c.said) : quiet("끌어 쓴 문장을 따로 찾지 못했습니다. 참조판례로만 적었을 수 있습니다."),
      c.times > 1 && h("p", { class: "meta" }, `이 판결 안에서 ${c.times}번 인용했습니다. 위 글은 그 가운데 하나입니다.`),
      h("div", { class: "row" }, h("button", { type: "button", class: "btn", on: { click: () => peek({ type: "case", ...c }) } }, "요지 보기"),
        h("a", { class: "btn", href: caseHref(c) }, "전문 보기")))));
}

// ── 읽던 자리 ───────────────────────────────────────────────

const quoteOf = (p) => p.text.slice(0, 60);

/** 적어 둔 문단을 찾는다. 번호가 밀렸으면 첫머리 글귀로 찾는다. */
function findSpot(d) {
  const r = d.mine.reading;
  if (!r) return null;
  if (d.sections[r.sec]?.paras[r.para]?.text.startsWith(r.quote)) return { sec: r.sec, p: r.para };
  for (const [sec, s] of d.sections.entries()) {
    const p = s.paras.findIndex((x) => x.text.startsWith(r.quote));
    if (p >= 0) return { sec, p };
  }
  return null;
}

function savePlace() {
  now.timer = 0;
  const p = topPara();
  const s = p && now.d.sections[p.dataset.sec];
  if (!s || !["reason", "opinion"].includes(s.kind)) return;
  const [sec, para] = [Number(p.dataset.sec), Number(p.dataset.p)];
  const done = scrollY + innerHeight > document.documentElement.scrollHeight - 160
    && now.secs.every((x) => !x.el.open || x.shown() >= x.data.paras.length);      // 끝까지 읽었으면 지운다
  const key = done ? "done" : `${sec}.${para}`;
  // 보내지 못한 자리가 남아 있으면 그것과 견준다. 저장된 자리로 되돌아온 것도 새 자리라, 옛 대기분을 덮어써야 한다
  const last = unsent.has(now.ref) ? unsent.get(now.ref).key : now.saved;
  if (key === last || (!done && sec === now.d.sections.findIndex((x) => x.kind === "reason") && para < 2)) return;
  unsent.set(now.ref, { view: now, key, method: done ? "DELETE" : "PUT", body: done ? { ref: now.ref } : { ref: now.ref, sec, para, quote: quoteOf(s.paras[para]) } });
  sendPlaces();
}

const unsent = new Map();        // 판례 → 아직 서버에 닿지 못한 마지막 자리
let sending = false;
let again = false;               // 보내는 동안 새 자리나 "이어졌다" 신호가 왔다

/** 하나씩 차례로 보낸다. 서버가 받은 뒤에만 저장된 것으로 치고, 닿지 못한 것은 다음 기회에 다시 보낸다. */
async function sendPlaces() {
  if (sending) { again = true; return; }   // 지금 요청이 끝나면 한 번 더 돈다. 그 요청이 실패해도 마지막 자리가 간다
  sending = true;
  do {
    again = false;
    for (let job; (job = unsent.values().next().value);) {
      try {
        await send(job.method, "/api/reading", job.body);
        job.view.saved = job.key;
      } catch (e) {
        if (!(e.status >= 400 && e.status < 500)) break;       // 연결이 없거나 서버가 꺼졌다
      }
      if (unsent.get(job.body.ref) === job) unsent.delete(job.body.ref);
    }
  } while (again);
  sending = false;
}

export function watchReading() {
  addEventListener("scroll", () => {
    if (!now) return;
    clearTimeout(now.timer);
    now.timer = setTimeout(() => { if (now) savePlace(); }, 2500);
  }, { passive: true });
  addEventListener("online", sendPlaces);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") sendPlaces();
    if (document.visibilityState === "hidden" && now?.timer) { clearTimeout(now.timer); savePlace(); }
  });
}
