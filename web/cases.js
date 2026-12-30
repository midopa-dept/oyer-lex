import { h, show, quiet, fail, day, caseHref } from "./dom.js";
import { get } from "./api.js";
import { pieces, peek, fullText } from "./statute.js";

export function caseBadges(c) {
  return [
    c.en_banc && h("b", { class: "badge full" }, "전합"),
    h("span", {}, `${c.court} ${day(c.date)}`),
    c.gazette && h("b", { class: "badge" }, "공보"),
    c.cited > 0 && h("span", {}, `인용 ${c.cited.toLocaleString()}회`),
    c.changed && h("b", { class: "badge bad" }, c.changed === "폐기" ? "폐기됨" : "변경됨"),
    c.moved && h("b", { class: "badge" }, "옛 조문 번호"),
    !c.moved && c.old && h("b", { class: "badge" }, "구법"),
    c.unsplit_opinions && h("b", { class: "badge" }, "의견 구간 미분리(반대의견 포함 가능 · 원문 확인)"),
    c.unverified && h("b", { class: "badge" }, "출처 미확인 사본"),
  ];
}

export function hits(parts) {
  return (parts || []).map((x) => (x.hit ? h("mark", { class: "hit" }, x.t) : x.t));
}

/** 결론 딱지. 앞의 판단이나 법률을 뒤집은 것은 다른 색으로 보인다. */
export const resultBadge = (r) => r?.t && h("b", { class: r.turn ? "badge result turn" : "badge result" }, r.t);

/** 판례 카드. 첫 줄은 사건명·사건번호·결론, 쟁점은 한 줄, 그다음 요지 첫머리. 글은 모두 원문에서 자른 그대로다. */
export function caseCard(c) {
  const b = c.brief || { title: c.name, holding: null, issue: c.snippet || null };
  const answer = b.answer && h("b", { class: "answer" }, b.answer);
  return [
    h("span", { class: "cardhead" }, b.title && h("strong", { class: "ctitle" }, b.title, b.more > 0 && h("span", { class: "more" }, ` 외 ${b.more}`)),
      h("span", { class: "docket" }, c.case_no), resultBadge(b.result)),
    h("span", { class: "meta" }, caseBadges(c)),
    b.issue && h("span", { class: b.holding ? "cardissue one" : "cardissue" }, h("b", { class: "tag" }, "쟁점"), b.holding && answer, h("span", { class: "said" }, hits(b.issue)), !b.holding && answer),
    b.holding && h("span", { class: "cardhold" }, h("b", { class: "tag" }, "요지"), h("span", { class: "said" }, hits(b.holding))),
    b.units > 1 && h("span", { class: "cardmore" }, `쟁점 ${b.units}개 가운데 하나`),
  ];
}

export function caseRow(c) {
  return h("li", {}, h("a", { class: "row-link card", href: caseHref(c) }, caseCard(c)));
}

const quoted = (groups) => groups.map((g) => `‘${g.join(" + ")}’`).join(", ");

/** 낱말이 모두 든 것이 없어 넓혀 찾았다는 알림. 찾은 것이 물음과 꼭 맞지 않을 수 있음을 먼저 말한다. */
export function widened(how, what) {
  if (!how) return null;
  const text = how.how === "terms" ? `입력한 낱말이 모두 든 ${what}는 없어, 관련 법률 용어 ${quoted(how.words)}(으)로 찾은 관련 ${what}입니다.`
    : how.how === "pieces" ? `입력한 낱말이 그대로 든 ${what}는 없어, ${quoted(how.words)}(으)로 나눠 찾았습니다.`
      : `입력한 낱말이 모두 든 ${what}는 없습니다. ${quoted(how.words)} 가운데 일부가 든 ${what}를 가까운 순서로 보입니다.`;
  return h("p", { class: "meta widened", role: "note" }, h("b", { class: "badge" }, "넓혀 찾음"), ` ${text}`);
}

/** 줄마다 문단으로. 참조 위치는 줄 첫머리만큼 당긴다. */
function lines(text, refs = [], onRef) {
  let at = 0;
  return text.split("\n").map((t) => {
    const from = at;
    at += t.length + 1;
    const mine = refs.filter((r) => r.s >= from && r.e <= from + t.length).map((r) => ({ ...r, s: r.s - from, e: r.e - from }));
    return h("p", {}, pieces(t, { refs: mine, onRef }));
  });
}

/** 판시사항과 요지. 조문에서 열었으면 그 조문을 인용한 쟁점만 온다. 글 속 조문과 판례는 눌러서 본다. */
export function briefBody(b, onRef = (r) => peek(r)) {
  if (b.units.length) {
    return [
      b.units.map((u) => h("div", { class: "unit" }, h("h4", {}, "판시사항"), lines(u.question, u.question_refs, onRef),
        u.holding && [h("h4", {}, "요지"), lines(u.holding, u.holding_refs, onRef)])),
      b.total_units > b.units.length && h("p", { class: "meta" }, `이 판례의 쟁점 ${b.total_units}개 가운데 이 조문을 인용한 ${b.units.length}개입니다.`),
    ];
  }
  const away = b.archive_missing && h("p", { class: "meta" }, "요지와 전문은 원본 DB(legal_archive.db)를 함께 두어야 보입니다.");
  if (!b.issues && !b.holdings) return away || quiet("이 판례에는 판시사항과 요지가 없습니다. 전문을 보세요.");
  const block = (name, text, refs) => text && [h("h4", {}, name), lines(text, refs, onRef)];
  return h("div", { class: "unit" }, block("판시사항", b.issues, b.issues_refs), block("요지", b.holdings, b.holdings_refs), away);
}

// ── 조문 아래 관련 판례 ───────────────────────────────────────

export async function linkedList(box, law, sort) {
  const list = h("ul", { class: "cases" });
  const foot = h("div", {});
  show(box, list, foot);
  const more = async (cursor) => {
    show(foot, quiet("판례를 읽고 있습니다."));
    try {
      const r = await get("/api/linked", { law, sort, cursor });
      for (const c of r.items) list.append(linkedItem(c, law, sort));
      show(foot, r.next && h("button", { type: "button", class: "btn", on: { click: () => more(r.next) } }, "판례 더 보기"),
        r.hidden_unverified > 0 && h("p", { class: "meta" }, `출처 표시를 확인하지 못한 사본 ${r.hidden_unverified}건은 뺐습니다. 사건번호로 찾으면 볼 수 있습니다.`));
    } catch (e) { show(foot, fail(e, () => more(cursor))); }
  };
  await more(null);
}

function linkedItem(c, law, sort) {
  const body = h("div", { class: "case-body" });
  let state = 0;
  const load = async () => {
    state = 1;
    show(body, quiet("판시사항을 읽고 있습니다."));
    try {
      const b = await get("/api/brief", { court: c.court, no: c.case_no, date: c.date, law, sort });
      show(body,
        c.changed && h("p", { class: "warn" }, "뒤의 판결이 이 판례를 바꾼 것으로 읽힙니다. 자동으로 찾은 표시이니 전문에서 바꾼 판결을 확인하세요."),
        c.moved && h("p", { class: "warn" }, "이 법의 조문 번호가 통째로 바뀌기 전 판례입니다. 지금의 같은 번호 조문과 내용이 다를 수 있습니다."),
        briefBody(b), fullText(c));
    } catch (e) { state = 0; show(body, fail(e, load)); }
  };
  return h("li", {}, h("details", { on: { toggle: (e) => { if (e.currentTarget.open && !state) load(); } } },
    h("summary", { class: "card" }, caseCard(c)), body));
}

// ── 판례 탭 ────────────────────────────────────────────────

export async function casesView(main, query) {
  document.title = "판례";
  if (!query) {
    const r = await get("/api/recent-cases");
    show(main, h("h1", { class: "page" }, "판례"),
      h("p", { class: "meta" }, "사건번호나 낱말로 찾습니다. 낱말은 사건명, 판시사항, 요지에서 찾고 판결 이유는 찾지 않습니다."),
      r.recent.length > 0 && [h("h2", {}, "최근 본 판례"), h("ul", { class: "cases" }, r.recent.filter((x) => !x.target.gone).map((x) => {
        const t = x.target;
        return h("li", {}, h("a", { class: "row-link", href: caseHref(t) }, h("span", { class: "meta" }, `${t.court} ${day(t.date)}`), h("strong", {}, t.case_no), t.name && h("span", { class: "cname" }, t.name)));
      }))]);
    return;
  }
  const list = h("ul", { class: "cases" }), foot = h("div", {}), note = h("div", {});
  let full = false, turn = 0;
  const only = h("input", { type: "checkbox", id: "only-full", on: { change: (e) => { full = e.currentTarget.checked; list.replaceChildren(); more(null); } } });
  show(main, h("h1", { class: "page" }, `판례에서 ‘${query}’`), h("p", { class: "check" }, only, h("label", { for: "only-full" }, "전원합의체만")), note, list, foot);
  const more = async (cursor) => {
    const mine = ++turn;
    show(foot, quiet("찾고 있습니다."));
    try {
      const r = await get("/api/decisions", { q: query, cursor, en_banc: full ? 1 : null });
      if (mine !== turn) return;
      show(note, widened(r.relaxed, "판례"));
      for (const c of r.decisions) list.append(caseRow(c));
      show(foot, r.next ? h("button", { type: "button", class: "btn", on: { click: () => more(r.next) } }, "판례 더 보기")
        : !list.children.length && quiet("맞는 판례가 없습니다. 낱말을 줄이거나 띄어 써 보세요."));
    } catch (e) { if (mine === turn) show(foot, fail(e, () => more(cursor))); }
  };
  await more(null);
}
