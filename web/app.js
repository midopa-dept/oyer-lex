import { $, h, show, quiet, fail, toast, dropToast, openSide, setSideHome, split, day, lapsedBadge, pendingNote, reviewBadge, reviewNote, artHref, openHref, readHref, caseHref } from "./dom.js";
import { get } from "./api.js";
import { articleView, leaveArticle, watchSelection, statuteBody } from "./statute.js";
import { casesView, caseRow, hits, widened } from "./cases.js";
import { caseView, leaveCase, watchReading, emphasis, showContents } from "./reader.js";
import { readView, leaveRead, lastRead } from "./read.js";
import { tocOf, tocTree, heatMap, lapsedNote } from "./toc.js";
import { mineView, reviewView } from "./mine.js";

const main = $("main"), q = $("q");
let lawNow = "민법";        // 숫자만 치면 이 법의 조문으로 본다
let turn = 0, aborter = null;
const scrolls = new Map();
let lastHash = null, viaLink = false;

// ── 길 찾기 ────────────────────────────────────────────────

const parts = () => location.hash.replace(/^#\/?/, "").split("/").filter(Boolean).map((x) => { try { return decodeURIComponent(x); } catch { return x; } });

async function route() {
  const mine = ++turn;
  aborter?.abort();
  if (lastHash !== null) scrolls.set(lastHash, scrollY);
  const back = !viaLink && scrolls.has(location.hash);
  viaLink = false;
  lastHash = location.hash;
  leaveCase();
  leaveRead();
  leaveArticle();
  dropToast();
  const [page, a, b, c] = parts();
  // 읽는 화면끼리 오갈 때 오른쪽 칸은 그대로 둔다. 나머지 창은 닫는다
  const wide = ["a", "read", "case"].includes(page);
  document.documentElement.dataset.split = wide ? "1" : "0";
  if (!wide) setSideHome(null);
  if ($("sheet").open && !(wide && split() && $("sheet").dataset.side)) $("sheet").close();
  const tab = { cases: "cases", case: "cases", mine: "mine", review: "review" }[page] || "law";
  for (const t of document.querySelectorAll(".tabs a")) {
    if (t.dataset.tab === tab) t.setAttribute("aria-current", "page"); else t.removeAttribute("aria-current");
  }
  if (page === "cases" && a) { if (document.activeElement !== q) q.value = a; }
  else if (page !== "s") q.value = "";
  if (["a", "law", "read"].includes(page)) lawNow = a;
  $("chips").hidden = ["a", "read", "case", "review", "mine"].includes(page);
  paintChips();
  // 화면마다 새 상자에 그린 뒤 갈아 끼운다. 늦게 온 응답이 지금 화면을 덮지 못한다.
  const box = h("div", {});
  const alive = () => mine === turn;
  let settle = null;
  main.setAttribute("aria-busy", "true");
  try {
    if (page === "a") await articleView(box, a, b, Number(c) || null, alive);
    else if (page === "read") settle = await readView(box, a, Number(b) || 0, c, alive);
    else if (page === "law") await lawView(box, a);
    else if (page === "laws") await allLaws(box);
    else if (page === "case") await caseView(box, a, b, c, alive, back);
    else if (page === "cases") await casesView(box, a);
    else if (page === "mine") await mineView(box, a);
    else if (page === "review") await reviewView(box, a === "more");
    else if (page === "s") { if (document.activeElement !== q) q.value = a || ""; await searchView(box, a || ""); }
    else await homeView(box);
  } catch (e) {
    if (e.name === "AbortError") return;
    show(box, fail(e, route));
  }
  if (!alive()) return;
  main.removeAttribute("aria-busy");
  main.replaceChildren(box);
  if (page === "case") setSideHome(showContents);
  if (settle) { settle(); return; }
  const aim = page === "a" && c && box.querySelector(".aim");
  if (back) scrollTo(0, scrolls.get(location.hash));
  else if (aim) aim.scrollIntoView({ block: "center" });
  else scrollTo(0, 0);
}

// ── 첫 화면과 법 차례 ────────────────────────────────────────

let chipLaws = [["민", "민법"], ["상", "상법"], ["민소", "민사소송법"], ["형", "형법"], ["형소", "형사소송법"], ["헌", "대한민국헌법"], ["행소", "행정소송법"]];

function paintChips() {
  show($("chips"), chipLaws.map(([s, law]) => h("a", { href: `#/law/${encodeURIComponent(law)}`, "aria-label": law, "aria-current": law === lawNow && parts()[0] !== "laws" ? "true" : null }, s)),
    h("a", { href: "#/laws", "aria-current": parts()[0] === "laws" ? "true" : null }, "전체"));
}

async function homeView(main) {
  document.title = "oyer-lex";
  const d = await get("/api/home");
  const s = d.status, m = d.meta, last = lastRead();
  show(main,
    d.due > 0 && h("p", { class: "due" }, h("a", { href: "#/review" }, `오늘 복습할 조문이 ${Math.min(d.due, 12)}개 있습니다`)),
    everyLaw(d.kinds, m.law_count),
    coverage(m),
    last && h("p", { class: "due" }, h("a", { href: readHref(last.law, last.sort) }, `이어 읽기: ${last.law} ${last.article}`)),
    h("h1", { class: "page" }, "최근 본 조문"),
    d.recent.length ? h("ul", { class: "toc" }, d.recent.filter((r) => !r.target.gone).map((r) => h("li", {}, h("a", { href: artHref(r.target.law, r.target.sort) },
      h("span", { class: "num" }, `${r.target.law} ${r.target.article}`), h("span", {}, r.target.title || "", r.target.not_yet && h("b", { class: "badge" }, `${day(r.target.not_yet)} 시행 예정`))))))
      : quiet("위 칸에 ‘민107’처럼 쳐서 첫 조문을 펼쳐 보세요. 숫자만 치면 민법 조문이 열립니다."),
    h("p", { class: "source" }, `${day(s.built_on)}에 색인했습니다.`,
      s.index_stale && " 그 뒤에 원본 DB가 바뀌었습니다. 색인을 다시 만들어야 새 자료가 검색됩니다.",
      !s.archive_present && " 원본 DB가 보이지 않아 판례 본문과 개정 이력은 열리지 않습니다."),
    h("p", { class: "meta" }, `oyer-lex ${d.version || ""}, AGPL-3.0-or-later. `, d.source_url.startsWith("https://")
      && h("a", { href: d.source_url, rel: "noreferrer noopener", target: "_blank" }, "소스 코드")));
}

/** 몇 개를 실었는지 먼저 보이고 전체 목록으로 보낸다. 위의 줄임말 줄만 보면 기본 법만 든 것으로 읽힌다. */
function everyLaw(kinds = [], total = 0) {
  const acts = kinds.find((x) => x.kind === "법률"), rest = kinds.filter((x) => x !== acts);
  return h("a", { class: "every", href: "#/laws" }, h("b", {}, `법령 ${total.toLocaleString()}개 전체 보기 ›`),
    kinds.length > 0 && h("span", {}, [...(acts ? [acts] : []), ...rest].map((x) => `${x.kind} ${x.count.toLocaleString()}`).join(" · ")));
}

/** 무엇을 어디까지 실었는지. 여기 없는 법령과 판례는 찾아도 나오지 않는다. */
function coverage(m) {
  const courts = Object.entries(m.case_cutoffs || {}).map(([court, on]) => `${court} ${on}`).join(", ");
  return h("section", { class: "coverage", "aria-label": "수록 범위" }, h("dl", {}, [["법령", `${m.law_count.toLocaleString()}개`], ["시행 중인 조문", `${m.articles_now.toLocaleString()}개`],
    m.articles_lapsed > 0 && ["시행일 경과", `${m.articles_lapsed.toLocaleString()}개`],
    m.articles_future > 0 && ["시행 예정", `${m.articles_future.toLocaleString()}개`],
    ["판례", `${m.decision_count.toLocaleString()}건`]].filter(Boolean)
    .map(([k, v]) => h("div", {}, h("dt", {}, k), h("dd", {}, v)))),
    h("p", { class: "cutoff" }, `기준일: 법령 ${m.statute_cutoff || "알 수 없음"} · 판례 ${courts || m.case_cutoff || "알 수 없음"}`));
}

const FIRST = "ㄱㄱㄴㄷㄷㄹㅁㅂㅂㅅㅅㅇㅈㅈㅊㅋㅌㅍㅎ";
/** 첫 글자의 자음. 한글이 아니면 '기타'. */
function initial(name) {
  const c = name.replace(/^[^가-힣0-9A-Za-z]+/, "").charCodeAt(0) - 0xAC00;
  return c >= 0 && c < 11172 ? FIRST[Math.floor(c / 588)] : "기타";
}

async function allLaws(main) {
  document.title = "법 전체";
  const d = await get("/api/laws");
  const li = (x) => h("li", { class: x.repealed ? "gone" : null }, h("a", { href: `#/law/${encodeURIComponent(x.law)}` },
    h("span", { class: "tname" }, x.law, x.repealed && " (폐지)"), h("span", { class: "count" }, `${x.articles.toLocaleString()}조`)));
  const list = h("div", {});
  let kind = "", turn = 0;
  const browse = () => {
    const rows = d.laws.filter((x) => !kind || x.kind === kind);
    const groups = new Map();
    for (const x of rows) { const k = initial(x.law); groups.set(k, [...(groups.get(k) || []), x]); }
    const core = rows.filter((x) => x.core);
    show(list, core.length > 0 && [h("h2", {}, "자주 보는 법"), h("ul", { class: "toc" }, core.map(li))],
      h("h2", {}, "가나다순"), [...groups].sort(([a], [b]) => (a === "기타") - (b === "기타") || a.localeCompare(b, "ko")).map(([k, xs]) => {
        const box = h("ul", { class: "toc" });        // 이천 개가 넘어도 가볍게, 펼칠 때 그린다
        return h("details", { class: "fold", on: { toggle: (e) => { if (e.currentTarget.open && !box.childNodes.length) box.append(...xs.map(li)); } } },
          h("summary", {}, `${k} `, h("span", { class: "count" }, `${xs.length}개`)), box);
      }));
  };
  const find = async () => {
    const mine = ++turn, text = box.value.trim();
    if (!text) { browse(); return; }
    try {
      const r = await get("/api/laws", { q: text, kind });
      if (mine !== turn) return;
      show(list, r.laws.length ? h("ul", { class: "toc" }, r.laws.slice(0, 200).map(li)) : quiet("그 이름의 법령은 수록하지 않았습니다. 없는 법령이라는 뜻은 아닙니다."),
        r.laws.length > 200 && h("p", { class: "meta" }, `${r.laws.length}개 가운데 200개를 보였습니다. 이름을 더 적어 보세요.`));
    } catch (e) { if (mine === turn) show(list, fail(e, find)); }
  };
  let wait = 0;
  const box = h("input", { type: "search", class: "filter", "aria-label": "법령 이름으로 거르기", placeholder: "법령 이름, 줄임말(주임법, 공정거래법)", maxlength: "100", on: { input: () => { clearTimeout(wait); wait = setTimeout(find, 100); } } });
  const kinds = h("div", { class: "kindrow", role: "group", "aria-label": "법령 종류" }, [["", "전체", d.total], ...d.kinds.map((x) => [x.kind, x.kind, x.count])].map(([k, label, n]) =>
    h("button", { type: "button", class: "chip", "aria-pressed": String(k === kind), on: { click: (e) => {
      kind = k;
      for (const b of e.currentTarget.parentElement.children) b.setAttribute("aria-pressed", String(b === e.currentTarget));
      find();
    } } }, `${label} ${n.toLocaleString()}`)));
  browse();
  show(main, h("h1", { class: "page" }, "법 전체"), coverage(d.meta), box, kinds, list);
}

async function lawView(main, name) {
  const d = await tocOf(name);
  document.title = name;
  show(main, h("h1", { class: "page" }, name), d.repealed_on && h("p", { class: "warn" }, `${day(d.repealed_on)}에 폐지된 법입니다.`), lapsedNote(d),
    heatMap(d), h("p", {}, h("a", { class: "btn", href: readHref(name) }, "전체 연속 읽기")),
    !d.outline && d.sections.length > 0 && h("p", { class: "meta" }, "수록한 원문에 편·장·절 제목이 없어 조문 번호로 나눴습니다."),
    tocTree(d));
}

// ── 찾기 ───────────────────────────────────────────────────

let lastResult = null;

const findHref = (text) => `#/s/${encodeURIComponent(text)}`;
const words = (label, xs, href = findHref) => xs?.length > 0 && h("p", { class: "try" }, h("span", { class: "meta" }, label), xs.map((x) => h("a", { class: "chip", href: href(x) }, x)));

/** 맞는 것이 없거나 넓혀 찾았을 때 눌러 볼 말들. */
const suggestion = (s) => s && [words("혹시 이 말인가요?", s.terms), words("이름이 비슷한 법", s.laws, (n) => `#/law/${encodeURIComponent(n)}`), words("낱말 하나씩 찾기", s.words), words("이렇게 찾아 보세요", s.examples)];

const articleRow = (x) => h("li", {}, h("a", { class: "row-link", href: artHref(x.law, x.sort) },
  h("span", { class: "meta" }, x.law, " ", x.told && h("b", { class: "badge told" }, "관련 조문"), reviewBadge(x.review), lapsedBadge(x.lapsed), x.not_yet && h("b", { class: "badge" }, `${day(x.not_yet)} 시행 예정`)),
  h("strong", {}, x.article), x.title && h("span", { class: "cname" }, x.title), h("span", { class: "snip" }, hits(x.snippet))));

async function searchView(main, text) {
  document.title = "찾기";
  if (!text.trim()) return homeView(main);
  aborter = new AbortController();
  const r = await get("/api/search", { q: text, law: lawNow }, aborter.signal);
  lastResult = { text, r };
  const none = !r.direct && !r.law_hit && !r.articles.length && !r.decisions.length && !r.law_names?.length;
  show(main,
    r.direct && h("section", { class: "direct" }, h("h2", {}, h("a", { href: artHref(r.direct.law, r.direct.sort, r.direct.para) }, `${r.direct.law} ${r.direct.article}`, r.direct.title && h("span", { class: "cname" }, r.direct.title))),
      pendingNote(r.direct), r.direct.lapsed_on && h("p", { class: "meta" }, lapsedBadge(r.direct.lapsed_on)), reviewNote(r.direct),
      statuteBody(r.direct.paras, { focusPara: r.direct.para }), h("a", { class: "btn main wide", href: artHref(r.direct.law, r.direct.sort, r.direct.para) }, "이 조문 펼치기")),
    r.near && h("div", {}, quiet(`${r.label}는 색인에 없습니다.`), r.near.length > 0 && h("ul", { class: "toc" }, r.near.map((x) => h("li", {}, h("a", { href: artHref(x.law, x.sort) }, h("span", { class: "num" }, x.article), h("span", {}, x.title || "")))))),
    r.law_hit && h("ul", { class: "toc" }, h("li", {}, h("a", { href: `#/law/${encodeURIComponent(r.law_hit.law)}` }, h("span", { class: "num" }, r.law_hit.law), h("span", {}, `조문 ${r.law_hit.articles.toLocaleString()}개`)))),
    r.law_names?.length > 0 && h("ul", { class: "toc" }, r.law_names.map((n) => h("li", {}, h("a", { href: `#/law/${encodeURIComponent(n)}` }, h("span", {}, n))))),
    r.suggest?.terms.length > 0 && words("혹시 이 말인가요?", r.suggest.terms),
    r.articles.length > 0 && [h("h2", {}, r.law ? `${r.law} 조문` : "조문"), widened(r.relaxed?.articles, "조문"), h("ul", { class: "cases" }, r.articles.map(articleRow))],
    r.decisions.length > 0 && [h("h2", {}, r.kind === "case" && !r.exact ? `${r.label}로 시작하는 판례` : "판례"), widened(r.relaxed?.decisions, "판례"), h("ul", { class: "cases" }, r.decisions.map(caseRow)),
      r.next && h("p", {}, h("a", { class: "btn", href: `#/cases/${encodeURIComponent(text)}` }, "판례만 더 보기"))],
    none && !r.near && quiet(r.too_short ? "두 글자 이상 치면 찾습니다." : r.kind === "case" ? `${r.label} 판례가 색인에 없습니다. 없는 판례라는 뜻은 아닙니다.` : "맞는 조문이나 판례가 없습니다. 낱말을 줄이거나 띄어 써 보세요."),
    r.suggest && suggestion({ ...r.suggest, terms: [] }));
}

let typing = 0;
q.addEventListener("input", () => {
  clearTimeout(typing);
  typing = setTimeout(() => {
    const text = q.value.trim();
    const onCases = parts()[0] === "cases";
    const to = text ? (onCases ? `#/cases/${encodeURIComponent(text)}` : `#/s/${encodeURIComponent(text)}`) : onCases ? "#/cases" : "#/";
    if (to === location.hash) return;
    // 한 글자 칠 때마다 뒤로 가기가 쌓이지 않게 한다
    if (["s", "cases"].includes(parts()[0])) { history.replaceState(null, "", to); route(); } else { viaLink = true; location.hash = to; }
  }, 130);
});

$("search").addEventListener("submit", async (e) => {
  e.preventDefault();
  clearTimeout(typing);
  const text = q.value.trim();
  if (!text) return;
  try {
    const r = lastResult?.text === text ? lastResult.r : await get("/api/search", { q: text, law: lawNow });
    lastResult = { text, r };
    // 연속 통독은 시행 중인 조문만 잇는다. 시행 전인 조문은 언제나 한 조문 화면에서 연다
    const go = r.direct ? (r.direct.not_yet ? artHref : openHref)(r.direct.law, r.direct.sort, r.direct.para)
      : r.kind === "case" && r.exact && r.decisions.length === 1 ? caseHref(r.decisions[0])
      : r.law_hit ? `#/law/${encodeURIComponent(r.law_hit.law)}` : parts()[0] === "cases" ? `#/cases/${encodeURIComponent(text)}` : `#/s/${encodeURIComponent(text)}`;
    q.blur();
    viaLink = true;
    if (go === location.hash) route(); else location.hash = go;
  } catch (err) { toast(err.message); }
});

// ── 보기 설정 ───────────────────────────────────────────────

$("view-btn").addEventListener("click", () => {
  const v = window.lexView;
  const pick = (name, label, options) => h("fieldset", { class: "pick" }, h("legend", {}, label), options.map(([val, text]) => {
    const id = `v-${name}-${val}`;
    return h("span", {}, h("input", { type: "radio", name: `v-${name}`, id, checked: v.get(name) === val, on: { change: () => v.set(name, val) } }), h("label", { for: id }, text));
  }));
  openSide("보기 설정",
    pick("theme", "바탕", [["dark", "다크"], ["sepia", "종이 (세피아)"], ["light", "밝음"]]),
    pick("font", "본문 글꼴", [["serif", "명조 (법전)"], ["gothic", "고딕"]]),
    pick("size", "본문 글자 크기", [["1", "작게"], ["2", "보통"], ["3", "크게"], ["4", "더 크게"]]),
    pick("lead", "줄 간격", [["1", "좁게"], ["2", "보통"], ["3", "넓게"]]),
    pick("mode", "차례에서 조문을 열 때", [["one", "한 조문씩"], ["read", "연속 통독"]]),
    h("fieldset", { class: "pick" }, h("legend", {}, "조문 본문 표시"), h("span", {}, h("input", { type: "checkbox", id: "v-cue", checked: v.get("cue") === "1", on: { change: (e) => v.set("cue", e.currentTarget.checked ? "1" : "0") } }),
      h("label", { for: "v-cue" }, "단서(다만,)와 기간·비율·수량을 옅게 짚기"))),
    h("fieldset", { class: "pick" }, h("legend", {}, "판례 본문 강조"),
      [["key", "요지와 같은 대목"], ["sign", "신호어"]].map(([k, text]) => h("span", {}, h("input", { type: "checkbox", id: `lit-${k}`, checked: emphasis[k], on: { change: (e) => emphasis.set(k, e.currentTarget.checked) } }), h("label", { for: `lit-${k}` }, text)))),
    h("p", { class: "meta legend lit-sign" }, h("span", { class: "sig sig-turn" }, "다만"), " 전환과 예외, ", h("span", { class: "sig sig-end" }, "보아야 한다"), " 결론, ",
      h("span", { class: "sig sig-proof" }, "증명책임"), " 증명, ", h("span", { class: "sig sig-rule" }, "파기환송"), " 심판과 원심의 잘못"),
    h("p", { class: "meta" }, "연 적 있는 조문과 판례는 연결이 없어도 다시 볼 수 있게 이 기기에 사본을 둡니다."),
    h("button", { type: "button", class: "btn", on: { click: async () => {
      if ("caches" in window) for (const k of await caches.keys()) if (k.startsWith("oyer-lex-data")) await caches.delete(k);
      try { for (const k of Object.keys(localStorage)) if (k.startsWith("draft:")) localStorage.removeItem(k); } catch { /* 저장이 막힌 창 */ }
      toast("사본과 쓰다 만 메모를 이 기기에서 지웠습니다.");
    } } }, "사본과 쓰다 만 메모 지우기"));
});
$("sheet").addEventListener("click", (e) => { if (e.target === e.currentTarget && !e.currentTarget.dataset.side) e.currentTarget.close(); });

// ── 자판, 링크, 서비스 워커 ───────────────────────────────────

document.addEventListener("click", (e) => {
  const a = e.target.closest?.('a[href^="#"]');
  if (!a || e.defaultPrevented) return;
  viaLink = true;
  if (a.getAttribute("href") === location.hash) { viaLink = false; scrollTo(0, 0); if (a.dataset.tab) q.focus(); }
});
document.addEventListener("keydown", (e) => {
  if (e.target.closest?.("input, textarea, dialog") || e.metaKey || e.ctrlKey || e.altKey) return;
  if (e.key === "/") { e.preventDefault(); q.focus(); }
  if (e.key === "ArrowLeft") $("tools").querySelector('[aria-label^="이전 조문 제"]')?.click();
  if (e.key === "ArrowRight") $("tools").querySelector('[aria-label^="다음 조문 제"]')?.click();
});
addEventListener("hashchange", route);
history.scrollRestoration = "manual";
watchSelection();
watchReading();
route();

if ("serviceWorker" in navigator && isSecureContext) {
  const policy = window.trustedTypes?.createPolicy("oyer-lex-sw", { createScriptURL: (u) => { if (u !== "/sw.js") throw new TypeError(u); return u; } });
  navigator.serviceWorker.register(policy ? policy.createScriptURL("/sw.js") : "/sw.js").catch(() => {});
}
