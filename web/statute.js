import { $, h, icon, show, quiet, fail, toast, openSheet, openSide, leaveSheet, split, sheetTurn, day, lapsedBadge, pendingNote, reviewNote, artHref, readHref, artRef, caseHref } from "./dom.js";
import { get, send } from "./api.js";
import { linkedList, caseBadges, briefBody, hits } from "./cases.js";
import { rulingBody } from "./reader.js";
import { sideToc } from "./toc.js";

export const KINDS = [["요건", "요건"], ["효과", "효과"], ["예외", "예외·단서"], ["함정", "함정·주의"]];
let veilOn = false;
let current = null;   // 지금 읽는 조문
let paintTools = null;                 // 도구 줄을 원래대로 그리는 함수
const live = new WeakMap();            // 본문 상자 → 조문. 글자를 골랐을 때 어느 조문인지 안다

export const veiled = () => veilOn;
export const setVeil = (on) => { veilOn = on; };
/** 지금 읽는 조문과 도구 줄을 알려 준다(이어 읽기 화면에서 쓴다). */
export const reading = (a, paint) => { current = a; paintTools = paint; };

// ── 본문 그리기 ─────────────────────────────────────────────

// 서버가 주는 자리(s, e)는 UTF-16 단위라 slice 에 그대로 쓴다.
/** 글을 표시·참조·가림막·강조 경계에서 잘라 노드로 만든다. 이어 붙인 글자는 원문과 같다. 구간 이름표는 글자 없는 요소에 그린다. */
export function pieces(text, { refs = [], marks = [], veils = [], keys = [], signs = [], zones = [], cues = [], onRef } = {}) {
  const cuts = new Set([0, text.length]);
  for (const x of [...refs, ...marks, ...veils, ...keys, ...signs, ...cues]) { cuts.add(x.s); cuts.add(x.e); }
  for (const z of zones) cuts.add(z.s);
  const at = [...cuts].filter((n) => n >= 0 && n <= text.length).sort((a, b) => a - b);
  const covers = (list, s) => list.find((x) => x.s <= s && s < x.e);
  const out = [];
  for (let i = 0; i + 1 < at.length; i++) {
    const [s, e] = [at[i], at[i + 1]];
    let node = document.createTextNode(text.slice(s, e));
    const v = covers(veils, s), r = covers(refs, s), m = covers(marks, s);
    const k = covers(keys, s), g = covers(signs, s), z = zones.find((x) => x.s === s);
    if (z) out.push(h("i", { class: `zone z-${z.k}`, data: { at: s, label: z.label } }));
    if (v) {
      node = h("button", { type: "button", class: "veil", "aria-pressed": "false", "aria-label": `가린 말(${v.kind}). 눌러서 보기`,
        data: { veil: v.s }, on: { click: revealVeil } }, node);
    } else if (r) {
      node = h("a", { class: r.old ? "ref old" : "ref", href: r.type !== "case" ? artHref(r.law, r.sort) : r.court ? caseHref(r) : "#/s/" + encodeURIComponent(r.case_no),
        on: { click: (ev) => { ev.preventDefault(); onRef(r); } } }, node);
    }
    const q = covers(cues, s);
    if (q) node = h("span", { class: `tip-${q.k}` }, node);
    if (g) node = h("span", { class: `sig sig-${g.k}` }, node);
    if (k) node = h("span", { class: "key", data: k.s === s ? { at: s } : {} }, node);
    out.push(m ? h("mark", { class: "k-" + m.kind, title: m.kind }, node) : node);
  }
  return out;
}

function revealVeil(ev) {
  const on = ev.currentTarget.getAttribute("aria-pressed") !== "true";
  for (const b of ev.currentTarget.closest(".ptext").querySelectorAll(`[data-veil="${ev.currentTarget.dataset.veil}"]`)) {
    b.setAttribute("aria-pressed", String(on));
    if (on) b.removeAttribute("aria-label"); else b.setAttribute("aria-label", "가린 말. 눌러서 보기");
  }
}

export function statuteBody(paras, { marks = [], veil = false, focusPara = null, onRef = peek, onMark = null, own = null } = {}) {
  let para = null;
  return h("div", { class: "statute" }, paras.map((p, i) => {
    if (p.table) return h("pre", { class: "ptable", tabindex: "0" }, p.text);
    if (/^[①-⑳㉑-㉟]$/.test(p.mark)) para = circled(p.mark);
    // 같은 조문의 항·호는 창을 띄우지 않고 읽던 줄 바로 아래에 펼친다
    const follow = (r) => {
      const part = own && r.type === "para" && r.law === own.law && r.sort === own.sort ? excerpt(paras, r) : [];
      if (part.length) unfold(row, `${r.para}-${r.item || ""}`, () => [statuteBody(part, { onRef })]);
      else onRef(r);
    };
    const body = pieces(p.text, { refs: p.refs, veils: veil ? p.veils : [], cues: p.cues, marks: marks.filter((m) => m.para === i && !m.lost), onRef: follow });
    const sign = p.mark || "¶";
    const label = p.mark ? `${p.mark} 표시하기` : "이 문단 표시하기";
    const applied = (p.refs || []).filter((r) => r.apply);
    const row = h("div", { class: `para lv${p.level}${p.mark ? "" : " plain"}${focusPara && focusPara === para ? " aim" : ""}`, data: { p: i } },
      onMark ? h("button", { type: "button", class: "pmark", "aria-label": label, on: { click: () => onMark(i) } }, sign)
        : h("span", { class: "pmark" }, p.mark),
      h("p", { class: "ptext" }, body, p.tags && h("small", { class: "tags" }, p.tags)),
      applied.length > 0 && h("button", { type: "button", class: "chip", "aria-expanded": "false", on: { click: (e) => {
        e.currentTarget.setAttribute("aria-expanded", String(unfold(row, "apply", () => applied.map((r, k) => borrowed(r, k, own, paras, onRef)))));
      } } }, "준용 대조"));
    return row;
  }));
}

/** 줄 아래에 펼치거나 접는다. 펼쳤으면 true. */
function unfold(row, key, make) {
  const next = row.nextElementSibling;
  const old = next?.classList.contains("slot") ? next : null;
  row.querySelector(":scope > .chip")?.setAttribute("aria-expanded", "false");
  old?.remove();
  if (old?.dataset.key === key) return false;
  row.after(h("div", { class: "slot", data: { key } }, make()));
  return true;
}

/** 준용하는 조문의 글을 그대로 옆에 놓는다. 많으면 뒤의 것은 접어 둔다. */
function borrowed(r, k, own, paras, onRef) {
  if (own && r.type === "para" && r.law === own.law && r.sort === own.sort) {
    const part = excerpt(paras, r);
    return part.length > 0 && statuteBody(part, { onRef });
  }
  const box = h("div", {}, quiet("조문을 읽고 있습니다."));
  let asked = false;
  const load = async () => {
    asked = true;
    try {
      const d = await get("/api/peek", { law: r.law, sort: r.sort, to: r.to_sort });
      show(box, d.items.map((a) => h("section", { class: "peek-item" },
        h("h4", {}, h("a", { href: artHref(a.law, a.sort, r.para) }, `${a.law} ${a.article}${a.title ? ` ${a.title}` : ""}`), " ", lapsedBadge(a.lapsed_on)), reviewNote(a),
        statuteBody(a.paras, { focusPara: d.items.length === 1 ? r.para : null, onRef, own: a }))),
        d.more > 0 && h("p", { class: "meta" }, `이 묶음에 ${d.more}개 조문이 더 있습니다.`));
    } catch (e) { asked = false; show(box, fail(e, load)); }
  };
  if (k < 3) { load(); return box; }
  const num = (s) => `제${Math.floor(s / 100)}조${s % 100 ? `의${s % 100}` : ""}`;
  return h("details", { class: "fold", on: { toggle: (e) => { if (e.currentTarget.open && !asked) load(); } } },
    h("summary", {}, `${r.law} ${num(r.sort)}${r.to_sort ? `부터 ${num(r.to_sort)}까지` : ""}`), box);
}

/** 같은 조문에서 가리킨 항이나 호만 골라낸다. 없으면 빈 목록. */
function excerpt(paras, r) {
  const last = r.to_para || r.para;
  let para = null, item = null;
  return paras.filter((p) => {
    if (/^[①-⑳㉑-㉟]$/.test(p.mark)) { para = circled(p.mark); item = null; }
    if (p.level === 1) item = p.mark.replace(/\.$/, "");
    if (r.para ? !(para >= r.para && para <= last) : para !== null) return false;
    return !r.item || (item === r.item && p.level > 0);
  });
}

function circled(ch) {
  const c = ch.codePointAt(0);
  return c >= 0x3251 ? c - 0x3251 + 21 : c - 0x2460 + 1;
}

// ── 참조 조문 엿보기 ─────────────────────────────────────────

const trail = [];        // 창 안에서 거쳐 온 것과 그때의 스크롤 자리
let shown = -1;          // 이 함수가 마지막으로 그린 시트의 차례
const peeking = () => sheetTurn() === shown;
$("sheet").addEventListener("cancel", (e) => { if (peeking() && trail.length) { e.preventDefault(); stepBack(); } });     // 기기의 뒤로 가기, Esc

export async function peek(ref, isBack, y = 0) {
  if (!peeking()) trail.length = 0;
  else if (!isBack) trail.push({ ref: peek.now, y: $("sheet").scrollTop });
  peek.now = ref;
  let mine = 0;
  const draw = (...x) => { const el = openSide(...x); mine = shown = sheetTurn(); return el; };
  const late = () => sheetTurn() !== mine;       // 그사이 닫혔거나 다른 것이 그려졌다
  const d = draw("찾는 중", quiet("조문을 읽고 있습니다."));
  try {
    if (ref.type === "ruling") {
      const body = await rulingOf(ref);
      if (late()) return;
      draw(ref.case_no, back(), h("p", {}, h("a", { class: "btn", href: caseHref(ref), on: { click: leaveSheet } }, "이 판례 화면으로")), body);
      d.scrollTop = y;
      return;
    }
    if (ref.type === "case") {
      // 어느 판결인지 이미 알면 바로, 번호만 알면 찾아서 연다
      const found = ref.court ? null : await get("/api/search", { q: ref.case_no });
      if (late()) return;
      if (found?.exact && found.decisions.length > 1) {
        draw(ref.case_no, back(), h("p", { class: "meta" }, "이 번호를 쓰는 판결이 여럿입니다. 본문에 적힌 선고일과 맞는 것을 고르세요."),
          h("ul", { class: "cases" }, found.decisions.map((x) => h("li", {}, h("a", { class: "row-link", href: caseHref(x), on: { click: (e) => { e.preventDefault(); peek({ type: "case", ...x }); } } },
            h("span", { class: "meta" }, caseBadges(x)), h("strong", {}, x.case_no), x.name && h("span", { class: "cname" }, x.name))))));
        d.scrollTop = y;
        return;
      }
      const c = ref.court ? ref : found.decisions[0];
      const body = h("div", {}, quiet("판시사항을 읽고 있습니다."));
      draw(ref.case_no, back(), h("p", { class: "meta" }, caseBadges(c)), c.name && h("p", { class: "cname" }, c.name), body,
        fullText(c));
      const b = await get("/api/brief", { court: c.court, no: c.case_no, date: c.date });
      if (late()) return;
      show(body, c.changed && h("p", { class: "warn" }, "뒤의 판결이 이 판례를 바꾼 것으로 읽힙니다. 전문에서 확인하세요."), briefBody(b));
      d.scrollTop = y;
      return;
    }
    const r = await get("/api/peek", { law: ref.law, sort: ref.sort, to: ref.to_sort });
    if (late()) return;
    const one = r.items.length === 1 ? r.items[0] : null;
    const here = one && current && one.law === current.law && one.sort === current.sort;
    draw(one ? `${one.law} ${one.article}` : `${ref.law} ${r.items[0].article}부터 ${r.items.at(-1).article}`,
      back(),
      ref.old && h("p", { class: "warn" }, "판례가 인용한 것은 옛 조문일 수 있습니다. 아래는 지금 시행 중인 조문입니다."),
      r.items.map((a) => h("section", { class: "peek-item" },
        one ? a.title && h("p", { class: "ptitle" }, a.title)
          : h("h3", {}, h("a", { href: artHref(a.law, a.sort), on: { click: leaveSheet } }, `${a.article}${a.title ? ` ${a.title}` : ""}`)),
        a.lapsed_on && h("p", { class: "meta" }, lapsedBadge(a.lapsed_on)), pendingNote(a), reviewNote(a),
        statuteBody(a.paras, { focusPara: one ? ref.para : null, onRef: (x) => peek(x), own: a }))),
      r.more > 0 && h("p", { class: "meta" }, `이 묶음에 ${r.more}개 조문이 더 있습니다.`),
      one && !here && h("a", { class: "btn main", href: artHref(one.law, one.sort, ref.para), on: { click: leaveSheet } }, "이 조문으로 이동"));
    if (y) d.scrollTop = y; else d.querySelector(".aim")?.scrollIntoView({ block: "center" });
  } catch (e) {
    if (late()) return;
    draw(ref.type === "case" ? "판례를 읽지 못했습니다" : "조문을 읽지 못했습니다", back(), fail(e, () => peek(ref, true)));
  }
}

const rulingOf = async (c) => rulingBody(await get("/api/decision", { court: c.court, no: c.case_no, date: c.date }));

/** 넓은 화면에서는 조문을 둔 채 오른쪽 칸에서 전문을 읽고, 좁은 화면에서는 판례 화면으로 간다. */
export const fullText = (c) => h("a", { class: "btn main", href: caseHref(c), on: { click: (e) => {
  if (split()) { e.preventDefault(); peek({ type: "ruling", court: c.court, case_no: c.case_no, date: c.date }); } else leaveSheet();
} } }, "전문 보기");

document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape" || $("sheet").dataset.side !== "on" || e.target.closest?.("input, textarea")) return;
  if (peeking() && trail.length) stepBack(); else $("sheet").close();
});

function back() {
  return trail.length > 0 && h("button", { type: "button", class: "btn", on: { click: stepBack } }, "앞에 보던 것");
}

function stepBack() {
  const { ref, y } = trail.pop();
  peek(ref, true, y);
}

// ── 조문 머리의 건수: 관련 판례, 이 조문을 부르는 조문, 개정 이력 ──────────

export function facts(a, cases = true) {
  const chip = (text, n, run) => n > 0 && h("button", { type: "button", class: "chip", on: { click: run } }, `${text} ${n.toLocaleString()}`);
  const list = [
    cases && chip("관련 판례", a.linked, () => { const box = h("div", {}); openSide(`${a.law} ${a.article} 관련 판례`, box); linkedList(box, a.law, a.sort); }),
    chip("이 조문을 부르는 조문", a.backrefs, () => backrefs(a)),
    a.versions > 1 && h("button", { type: "button", class: "chip", on: { click: () => revisions(a) } }, `개정 이력 ${a.versions}건`)].filter(Boolean);
  return list.length > 0 && h("p", { class: "facts" }, list);
}

function backrefs(a) {
  const list = h("ul", { class: "cases" }), foot = h("div", {});
  let last = null;
  openSide(`${a.law} ${a.article}를 부르는 조문`, h("p", { class: "meta" }, "준용하는 조문이 앞에 옵니다. 수록한 법령에서 글자로 찾은 것이며, 수록하지 않은 법령은 빠져 있습니다."), list, foot);
  const more = async (cursor) => {
    show(foot, quiet("찾고 있습니다."));
    try {
      const r = await get("/api/backrefs", { law: a.law, sort: a.sort, cursor });
      for (const x of r.items) {
        if (last !== x.apply) list.append(h("li", { class: "group" }, h("h3", {}, x.apply ? "준용하는 조문" : "인용하는 조문")));
        last = x.apply;
        list.append(h("li", {}, h("a", { class: "row-link", href: artHref(x.law, x.sort), on: { click: (e) => { e.preventDefault(); peek({ type: "article", law: x.law, sort: x.sort }); } } },
          h("strong", {}, `${x.law} ${x.article}${x.mark}`), x.title && h("span", { class: "cname" }, x.title), " ", lapsedBadge(x.lapsed_on), h("span", { class: "snip" }, hits(x.quote)))));
      }
      show(foot, r.next && h("button", { type: "button", class: "btn", on: { click: () => more(r.next) } }, "더 보기"));
    } catch (e) { show(foot, fail(e, () => more(cursor))); }
  };
  more(null);
}

const side = (parts, tag) => (parts ? parts.map((x) => (x.x ? h(tag, {}, x.t) : x.t)) : "");

async function revisions(a, old) {
  const title = `${a.law} ${a.article} 신·구조문`;
  let mine = 0;
  const draw = (...x) => { openSide(title, ...x); mine = sheetTurn(); };
  draw(quiet("옛 조문을 읽고 있습니다."));
  try {
    const r = await get("/api/article/history", { law: a.law, sort: a.sort, old });
    if (sheetTurn() !== mine) return;
    if (r.archive_missing) { draw(quiet("옛 조문은 원본 DB(legal_archive.db)를 함께 두어야 보입니다.")); return; }
    const picked = (v) => r.diff && v.state !== "now" && [r.diff.old, r.diff.new].includes(v.effective_from);
    const about = (v) => [v.revision_kind, v.law_no && `제${v.law_no.replace(/^0+/, "")}호`, v.promulgated_on && `${day(v.promulgated_on)} 공포`].filter(Boolean).join(", ");
    draw(h("ul", { class: "toc versions" }, r.versions.map((v) => h("li", {}, h("button", { type: "button", disabled: v.state === "now", "aria-current": picked(v) ? "true" : null, on: { click: () => revisions(a, v.effective_from) } },
        h("span", {}, `${day(v.effective_from)} 시행`), v.state !== "past" && h("b", { class: "badge" }, v.state !== "now" ? "시행 전" : v.lapsed ? "시행일 경과" : "지금"), h("span", { class: "meta" }, about(v)))))),
      r.diff && [h("div", { class: "diff", role: "group", "aria-label": "신·구조문 대조" }, h("h3", {}, `${day(r.diff.old)} 시행`), h("h3", {}, `${day(r.diff.new)} 시행`),
        // 한 단으로 접히는 좁은 화면에서는 안 바뀐 줄(same)을 한 번만 보인다
        r.diff.rows.map((x) => [h("div", { class: x.old && x.new && ![...x.old, ...x.new].some((p) => p.x) ? "was same" : "was" }, side(x.old, "del")), h("div", { class: "is" }, side(x.new, "ins"))])),
        h("p", { class: "meta" }, "왼쪽에서 그은 글자는 빠진 것이고, 오른쪽에서 짙은 글자는 들어온 것입니다. 두 글을 글자로 맞댄 결과입니다.")]);
  } catch (e) { if (sheetTurn() === mine) draw(fail(e, () => revisions(a, old))); }
}

// ── 조문 화면 ───────────────────────────────────────────────

/** 표시·가림막·참조가 다 붙은 조문 본문. 한 조문 화면과 이어 읽기가 같이 쓴다. */
export function textBox(a, para = null) {
  const text = h("div", { data: { art: a.sort } });
  live.set(text, a);
  const lost = () => {
    const gone = a.mine.highlights.filter((m) => m.lost);
    return gone.length > 0 && h("div", { class: "warn" }, h("p", {}, "조문이 바뀌어 자리를 찾지 못한 표시입니다."),
      gone.map((m) => h("p", {}, `${m.kind}: ${m.quote} `, h("button", { type: "button", class: "btn", on: { click: async () => {
        await removeMark(a, m.id); a.redraw(); } } }, "지우기"))));
  };
  a.redraw = () => show(text, statuteBody(a.paras, { marks: a.mine.highlights, veil: veilOn, focusPara: para, onMark: (i) => markSheet(a, i, a.redraw), own: a }), lost());
  a.redraw();
  return text;
}

export async function articleView(main, law, sort, para, alive) {
  const a = await get("/api/article", { law, sort });
  if (!alive()) return;
  current = a;
  const ref = artRef(law, sort);
  if (!a.not_yet) send("POST", "/api/history", { ref }).catch(() => {});
  document.title = `${law} ${a.article}`;
  const text = textBox(a, para);
  text.id = "text";
  show(main, h("article", { class: "reader", "aria-labelledby": "atitle" },
    h("p", { class: "where" }, h("a", { href: `#/law/${encodeURIComponent(law)}` }, law), a.place && h("span", {}, a.place),
      h("a", { class: "mode", href: readHref(law, a.sort), on: { click: () => window.lexView.set("mode", "read") } }, "연속 통독")),
    h("h1", { id: "atitle" }, h("span", { class: "num" }, a.article), a.title && h("span", { class: "name" }, a.title)),
    a.repealed_on && h("p", { class: "warn" }, `이 법은 ${day(a.repealed_on)}에 폐지되었습니다.`),
    a.lapsed_on && h("p", { class: "meta" }, lapsedBadge(a.lapsed_on), ` ${day(a.lapsed_on)} 전까지 시행된 글입니다. 그 뒤의 판은 아직 수록하지 않았습니다.`),
    pendingNote(a),
    reviewNote(a),
    facts(a, split()),
    text,
    a.upcoming && h("details", { class: "fold" }, h("summary", {}, `${day(a.upcoming.effective_from)}부터 바뀌는 조문`), reviewNote(a.upcoming), statuteBody(a.upcoming.paras)),
    noteBox(ref, a.mine.note),
    a.ox.length > 0 && oxDrawer(ref, a),
    a.linked > 0 && linkedDrawer(law, sort, a.linked),
    h("p", { class: "source" }, a.effective_from ? `이 조문의 시행일 ${day(a.effective_from)} ` : "", "국가법령정보센터 자료. 시험이나 실무에는 원문을 확인하세요.")));
  tools(a, ref, a.redraw);
  watchSwipe(main, a);
  sideToc(law, () => a.sort, alive);
}

export function leaveArticle() {
  current = paintTools = null;
  $("tools").hidden = true;
  delete $("tools").dataset.pick;
}

function tools(a, ref, draw) {
  const bar = $("tools");
  bar.hidden = false;
  bar.setAttribute("aria-label", "조문 도구");
  const go = (x) => { if (x) location.hash = artHref(a.law, x.sort); };
  const btn = (name, label, run, on) => h("button", { type: "button", "aria-pressed": on === undefined ? null : String(on), on: { click: run } }, name && icon(name), h("span", {}, label));
  const paint = () => {
    const prev = btn("prev", a.prev ? a.prev.article.slice(1) : "처음", () => go(a.prev));
    const next = btn("next", a.next ? a.next.article.slice(1) : "끝", () => go(a.next));
    prev.disabled = !a.prev; next.disabled = !a.next;
    prev.setAttribute("aria-label", a.prev ? `이전 조문 ${a.prev.article}` : "이전 조문 없음");
    next.setAttribute("aria-label", a.next ? `다음 조문 ${a.next.article}` : "다음 조문 없음");
    show(bar, prev,
      btn("veil", "가리기", () => {
        if (!veilOn && !a.paras.some((p) => p.veils?.length)) { toast("이 조문에는 가릴 만한 어구가 없습니다."); return; }
        veilOn = !veilOn; draw(); paint();
      }, veilOn),
      btn("search", "찾기", () => { scrollTo(0, 0); $("q").focus(); $("q").select(); }),
      btn("mark", "북마크", async () => {
        try { a.mine.bookmarked = (await send("PUT", "/api/bookmark", { ref, on: !a.mine.bookmarked })).bookmarked; paint(); } catch (e) { toast(e.message); }
      }, a.mine.bookmarked),
      btn("turn", a.mine.review ? "복습 중" : "복습 넣기", () => (a.mine.review ? reviewSheet(a, ref, paint) : addReview(a, ref, "주의", paint)), !!a.mine.review),
      next);
  };
  a.repaint = paintTools = paint;
  paint();
}

async function addReview(a, ref, reason, done) {
  try {
    a.mine.review = (await send("PUT", "/api/review-item", { ref, reason })).review;
    done?.();
    toast("내일부터 복습에 나옵니다.", { label: "단서 적기", run: () => reviewSheet(a, ref, done) });
  } catch (e) { toast(e.message); }
}

function reviewSheet(a, ref, done) {
  const r = a.mine.review;
  const input = h("textarea", { id: "cue", rows: "3", maxlength: "300" });
  input.value = r.cue || "";
  const d = openSheet("복습 단서",
    h("label", { for: "cue" }, "어떤 상황에서 이 조문을 꺼내나요?"),
    h("p", { class: "meta" }, "적어 두면 복습 앞면에 조문 번호 대신 이 글만 나옵니다. 시험 지문에는 조문 번호가 없습니다."),
    input,
    h("p", { class: "meta" }, r.paused ? "네 번 놓쳐서 멈춘 상태입니다. 복습 화면에서 다시 넣을 수 있습니다." : `다음 복습 ${day(r.due_on)}`),
    h("div", { class: "row" },
      h("button", { type: "button", class: "btn main", on: { click: async () => {
        try { a.mine.review = (await send("PUT", "/api/review-item", { ref, reason: r.reason, cue: input.value })).review; done?.(); d.close(); toast("단서를 저장했습니다."); } catch (e) { toast(e.message); }
      } } }, "저장"),
      h("button", { type: "button", class: "btn", on: { click: async () => {
        try { await send("DELETE", "/api/review-item", { ref }); a.mine.review = null; done?.(); d.close(); toast("복습에서 뺐습니다."); } catch (e) { toast(e.message); }
      } } }, "복습에서 빼기")));
}

// ── 표시 ───────────────────────────────────────────────────

async function saveMark(a, para, s, e, kind, whole) {
  const quote = a.paras[para].text.slice(s, e);
  const { id } = await send("POST", "/api/highlight", { ref: artRef(a.law, a.sort), para, s, e, kind, quote, whole });
  a.mine.highlights = a.mine.highlights.filter((m) => m.lost || m.para !== para || m.e <= s || m.s >= e);
  a.mine.highlights.push({ id, para, s, e, kind, quote, whole });
}

async function removeMark(a, id) {
  await send("DELETE", "/api/highlight", { id, ref: artRef(a.law, a.sort) });       // ref 는 서비스 워커가 낡은 사본을 골라 버릴 때 쓴다
  a.mine.highlights = a.mine.highlights.filter((m) => m.id !== id);
}

function kindButtons(run) {
  return KINDS.map(([k, label]) => h("button", { type: "button", class: `kind k-${k}`, on: { click: () => run(k), pointerdown: (e) => e.preventDefault() } }, label));
}

function markSheet(a, i, draw) {
  const p = a.paras[i];
  const mine = a.mine.highlights.filter((m) => m.para === i && !m.lost);
  const guard = async (fn) => { try { await fn(); draw(); $("sheet").close(); } catch (e) { toast(e.message); } };
  openSheet(p.mark ? `${p.mark} 표시` : "문단 표시",
    p.text && h("div", { class: "kinds" }, kindButtons((k) => guard(() => saveMark(a, i, 0, p.text.length, k, true)))),
    h("p", { class: "meta" }, "일부만 표시하려면 본문을 길게 눌러 고른 뒤 아래에 나오는 버튼을 누릅니다."),
    mine.map((m) => h("div", { class: "row line" }, h("p", {}, h("mark", { class: `k-${m.kind}` }, m.kind), " ", m.quote.length > 60 ? m.quote.slice(0, 60) + "…" : m.quote),
      h("button", { type: "button", class: "btn", on: { click: () => guard(() => removeMark(a, m.id)) } }, "지우기"))));
}

/** 본문에서 글자를 고르면 도구 줄이 표시 단추로 바뀐다. */
export function watchSelection() {
  let timer = 0;
  document.addEventListener("selectionchange", () => {
    clearTimeout(timer);
    timer = setTimeout(() => {
      if (!current) return;
      const pick = readSelection();
      const bar = $("tools");
      if (!pick) { if (bar.dataset.pick) { delete bar.dataset.pick; paintTools?.(); } return; }
      bar.dataset.pick = "1";
      const a = pick.a;
      show(bar, kindButtons(async (k) => {
        try {
          await saveMark(a, pick.para, pick.s, pick.e, k, false);
          getSelection().removeAllRanges();
          delete bar.dataset.pick;
          a.redraw?.();
          paintTools?.();
        } catch (e) { toast(e.message); }
      }));
    }, 180);
  });
}

function readSelection() {
  const sel = getSelection();
  if (!sel || sel.isCollapsed || !sel.rangeCount) return null;
  const r = sel.getRangeAt(0);
  const box = (n) => (n.nodeType === 1 ? n : n.parentElement)?.closest("[data-art] .ptext");
  const el = box(r.startContainer);
  if (!el || el !== box(r.endContainer)) return null;
  const a = live.get(el.closest("[data-art]"));
  if (!a || el.closest(".slot")) return null;            // 아래에 펼친 다른 글에는 표시하지 않는다
  const para = Number(el.closest(".para").dataset.p);
  const text = a.paras[para].text;
  const lead = document.createRange();
  lead.selectNodeContents(el);
  lead.setEnd(r.startContainer, r.startOffset);
  let s = lead.toString().length, e = Math.min(text.length, s + r.toString().length);
  while (s < e && /\s/.test(text[s])) s++;
  while (e > s && /\s/.test(text[e - 1])) e--;
  return e > s ? { a, para, s, e } : null;
}

// ── 옆으로 밀어 넘기기 ───────────────────────────────────────

function watchSwipe(main, a) {
  let from = null;
  main.onpointerdown = (e) => {
    // 화면 가장자리는 기기의 뒤로 가기 몫이다
    from = e.pointerType === "touch" && e.isPrimary && e.clientX > 28 && e.clientX < innerWidth - 28 && !e.target.closest("pre, textarea, input")
      ? { x: e.clientX, y: e.clientY, t: e.timeStamp } : null;
  };
  main.ontouchend = (e) => {
    const t = e.changedTouches[0];
    if (!from || !t || !getSelection().isCollapsed) { from = null; return; }
    const dx = t.clientX - from.x, dy = t.clientY - from.y;
    const quick = e.timeStamp - from.t < 600;
    from = null;
    if (!quick || Math.abs(dx) < 80 || Math.abs(dy) > 40) return;
    const to = dx < 0 ? a.next : a.prev;
    if (to) location.hash = artHref(a.law, to.sort);
  };
}

// ── 메모 ───────────────────────────────────────────────────

const draftKey = (ref) => `draft:${ref}`;
const store = {
  get(k) { try { return localStorage.getItem(k); } catch { return null; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch { /* 저장이 막힌 창 */ } },
  del(k) { try { localStorage.removeItem(k); } catch { /* 같음 */ } },
};

export function noteBox(ref, note) {
  const box = h("section", { class: "note", "aria-label": "메모" });
  const read = () => show(box,
    note && h("div", { class: "note-text" }, note.body),
    h("button", { type: "button", class: "btn", on: { click: () => edit(false) } }, note ? "메모 고치기" : "메모 쓰기"));
  const edit = (fromDraft) => {
    const area = h("textarea", { id: `note-${ref}`, rows: "6", maxlength: "20000" });
    area.value = (fromDraft && store.get(draftKey(ref))) || note?.body || "";
    area.addEventListener("input", () => store.set(draftKey(ref), area.value));
    const msg = h("p", { class: "warn", role: "alert", hidden: true });
    const save = async () => {
      try {
        note = (await send("PUT", "/api/note", { ref, body: area.value, base: note?.updated_at ?? null })).note;
        store.del(draftKey(ref));
        read();
        toast(note ? "메모를 저장했습니다." : "메모를 지웠습니다.");
      } catch (e) {
        msg.hidden = false;
        if (e.status === 409) {
          const other = e.data.current;
          note = other;
          show(msg, "다른 기기에서 먼저 고친 메모가 있습니다. 저장을 다시 누르면 지금 쓴 글로 바꿉니다.", other && h("span", { class: "note-text" }, other.body));
        } else msg.textContent = `${e.message} 쓴 글은 이 기기에 남아 있습니다.`;
      }
    };
    show(box, h("label", { for: `note-${ref}` }, "메모"),
      h("p", { class: "meta" }, "법전에 적힌 말은 옮기지 말고, 판례가 덧붙인 것과 헷갈린 이유를 적습니다. 마크다운으로 내보냅니다."),
      area, msg,
      h("div", { class: "row" }, h("button", { type: "button", class: "btn main", on: { click: save } }, "저장"),
        h("button", { type: "button", class: "btn", on: { click: () => { store.del(draftKey(ref)); read(); } } }, "그만두기")));
    if (!fromDraft) area.focus();
  };
  const draft = store.get(draftKey(ref));
  if (draft !== null && draft !== (note?.body ?? "")) edit(true); else read();
  return box;
}

// ── O/X 와 관련 판례 ─────────────────────────────────────────

function oxDrawer(ref, a) {
  // 답이 바로 위 조문에 적혀 있으므로 푸는 동안 조문을 접어 둔다
  const cover = (on) => {
    const text = $("text");
    if (!text) return;
    text.hidden = on;
    text.parentElement.querySelector(".covered")?.remove();
    if (on) text.before(h("p", { class: "covered meta" }, "O/X를 푸는 동안 조문을 접어 두었습니다. ",
      h("button", { type: "button", class: "btn", on: { click: () => cover(false) } }, "조문 보기")));
  };
  return h("details", { class: "fold", on: { toggle: (e) => cover(e.currentTarget.open) } }, h("summary", {}, `O/X ${a.ox.length}문제`),
    oxItems(a.ox, (b) => a.mine.review ? h("p", { class: "meta" }, "이미 복습에 들어 있습니다.")
      : h("button", { type: "button", class: "btn", on: { click: (e) => { e.currentTarget.disabled = true; addReview(a, ref, "오답", a.repaint); } } }, b)),
    h("p", { class: "meta" }, "누르기 전에 근거 문구를 먼저 떠올리세요. 찍어도 절반은 맞습니다."));
}

/** 카드 목록. missed 는 틀렸을 때 덧붙일 것을 만든다. */
export function oxItems(cards, missed) {
  const credits = [...new Set(cards.map((c) => c.credit).filter(Boolean))];
  return [cards.map((c) => {
      const out = h("div", { class: "ox-out", "aria-live": "polite" });
      const answer = (pick) => {
        for (const b of row.querySelectorAll("button")) b.disabled = true;
        const right = pick === c.answer;
        const [head, ...rest] = c.back.split("\n");
        show(out, h("p", { class: right ? "right" : "wrong" }, right ? "맞았습니다." : `틀렸습니다. 답은 ${c.answer}입니다.`),
          h("p", {}, head.replace(/^[OX]\.\s*/, "")), rest.map((t) => h("p", {}, t)),
          c.as_of && h("p", { class: "meta" }, `기준일 ${c.as_of}`), !right && missed && missed("이 조문을 복습에 넣기"));
      };
      const row = h("div", { class: "row" }, ["O", "X"].map((x) => h("button", { type: "button", class: "btn ox", "aria-label": x === "O" ? "맞다" : "틀리다", on: { click: () => answer(x) } }, x)));
      return h("div", { class: "ox" }, h("p", {}, c.front), row, out);
    }), credits.map((t) => h("p", { class: "meta" }, t))];
}

function linkedDrawer(law, sort, n) {
  const box = h("div", {});
  let loaded = false;
  return h("details", { class: "fold", on: { toggle: (e) => { if (e.currentTarget.open && !loaded) { loaded = true; linkedList(box, law, sort); } } } },
    h("summary", {}, "관련 판례 ", h("span", { class: "count" }, `${n.toLocaleString()}건`)), box);
}
