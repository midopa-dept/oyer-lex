import { h, show, quiet, toast, day, cautions, artHref, caseHref } from "./dom.js";
import { get, send } from "./api.js";
import { statuteBody, upcoming, KINDS } from "./statute.js";
import { briefBody } from "./cases.js";

const name = (t) => (t.type === "article" ? `${t.law} ${t.article}` : t.case_no);
const sub = (t) => (t.type === "article" ? t.title : t.name) || "";
const href = (t) => (t.type === "article" ? artHref(t.law, t.sort) : caseHref(t));
const link = (t) => h("a", { class: "tlink", href: href(t) }, h("strong", {}, name(t)), sub(t) && h("span", { class: "cname" }, sub(t)),
  t.gone && h("b", { class: "badge bad" }, "색인에 없음"), t.not_yet && h("b", { class: "badge" }, `${day(t.not_yet)} 시행 예정`));

// ── 메모·북마크 ─────────────────────────────────────────────

export async function mineView(main, tab) {
  document.title = "메모·북마크";
  const d = await get("/api/mine");
  const tabs = [["notes", "메모", d.notes.length], ["bookmarks", "북마크", d.bookmarks.length], ["highlights", "표시", d.highlights.length]];
  const now = tabs.some((t) => t[0] === tab) ? tab : "notes";
  const list = {
    notes: () => d.notes.map((n) => h("li", {}, link(n.target), h("p", { class: "note-text clip" }, n.body), h("p", { class: "meta" }, `고친 날 ${day(n.updated_at)}`))),
    bookmarks: () => d.bookmarks.map((b) => h("li", {}, link(b.target))),
    highlights: () => KINDS.map(([k, label]) => {
      const rows = d.highlights.filter((x) => x.kind === k);
      return rows.length > 0 && [h("li", { class: "group" }, h("h2", {}, label)), rows.map((x) => h("li", {}, link(x.target), h("p", {}, h("mark", { class: `k-${k}` }, x.quote))))];
    }),
  }[now]();
  const empty = { notes: "아직 메모가 없습니다. 조문이나 판례 아래의 ‘메모 쓰기’로 남깁니다.", bookmarks: "아직 북마크가 없습니다. 조문 아래 도구 줄에서 답니다.",
    highlights: "아직 표시가 없습니다. 조문의 ① 같은 항 번호를 누르거나 글자를 골라 남깁니다." }[now];
  show(main, h("h1", { class: "page" }, "메모·북마크"),
    h("nav", { class: "seg", "aria-label": "기록 종류" }, tabs.map(([id, label, n]) => h("a", { href: `#/mine/${id}`, "aria-current": id === now ? "page" : null }, `${label} ${n}`))),
    d[now].length ? h("ul", { class: "mine" }, list) : quiet(empty),
    h("p", { class: "source" }, h("a", { class: "btn", href: "/api/export.md", download: "" }, "마크다운으로 내보내기"),
      " 메모, 표시, 북마크, 복습 목록이 한 파일로 나옵니다."));
}

// ── 복습 ───────────────────────────────────────────────────

/** skipped 는 이번 복습에서 펼치지 못해 건너뛴 것. 다음 묶음을 받을 때 빼 달라고 한다. 화면을 새로 열면 비운다. */
export async function reviewView(main, extra, skipped = new Set()) {
  document.title = "복습";
  const q = await get("/api/review", { extra: extra ? 1 : null, skip: [...skipped].join("\n") });
  const line = [...q.items];
  const again = new Set();
  const paused = q.paused.length > 0 && h("details", { class: "fold" }, h("summary", {}, `네 번 놓친 것 ${q.paused.length}개`),
    h("p", { class: "meta" }, "되풀이만으로는 남지 않는 것들입니다. 비슷한 조문과 어디서 갈리는지, 왜 그런지를 메모에 한 줄 적고 다시 넣으세요."),
    h("ul", { class: "mine" }, q.paused.map((r) => h("li", {}, link(r.target), h("button", { type: "button", class: "btn", on: { click: async (e) => {
      const row = e.currentTarget.closest("li");
      try { await send("POST", "/api/review-item/resume", { ref: r.ref }); row.remove(); toast("내일부터 다시 나옵니다."); } catch (err) { toast(err.message); }
    } } }, "다시 넣기")))));

  const gone = q.gone.length > 0 && h("details", { class: "fold" }, h("summary", {}, `지금 자료에 없는 것 ${q.gone.length}개`),
    h("p", { class: "meta" }, "법이 바뀌어 없어졌거나 이 자료에 들어 있지 않은 조문과 판례입니다. 오늘 볼 것에 세지 않습니다. 복습에서 빼면 떠올릴 단서는 지워지고, 메모와 지난 판정은 남습니다."),
    h("ul", { class: "mine" }, q.gone.map((r) => h("li", {}, link(r.target), r.cue && h("p", {}, r.cue), h("button", { type: "button", class: "btn", on: { click: async (e) => {
      const row = e.currentTarget.closest("li");
      try {
        await send("DELETE", "/api/review-item", { ref: r.ref });
        const fold = row.closest("details"), left = fold.querySelectorAll("li").length - 1;
        row.remove(); toast("복습에서 뺐습니다. 메모는 남아 있습니다.");
        if (left) show(fold.querySelector("summary"), `지금 자료에 없는 것 ${left}개`); else fold.remove();
      } catch (err) { toast(err.message); }
    } } }, "복습에서 빼기")))));

  const retry = () => skipped.size > 0 && h("p", {}, `펼치지 못해 건너뛴 것이 ${skipped.size}개 있습니다. `, h("button", { type: "button", class: "btn", on: { click: () => reviewView(main, extra) } }, "다시 해 보기"));

  if (!line.length) {
    show(main, h("h1", { class: "page" }, "복습"),
      quiet(q.capped ? `오늘 ${q.done_today}개를 봤습니다. 남은 것은 내일부터 나눠서 나옵니다.`
        : q.skipped ? "더 볼 것이 없습니다." : q.total ? `오늘 볼 것이 없습니다.${q.next_due ? ` 다음은 ${day(q.next_due)}` : ""}` : "복습에 넣은 조문이 없습니다. 틀렸거나 헷갈린 조문에서 ‘복습’을 누르면 다음 날부터 나옵니다."),
      q.capped && h("p", {}, h("a", { class: "btn", href: "#/review/more" }, "그래도 더 보기")), retry(), gone, paused);
    return;
  }

  const total = line.length;
  let i = 0;
  const card = h("div", { class: "card" }), head = h("p", { class: "meta" });
  show(main, h("h1", { class: "page" }, "복습"), head, card, gone, paused);

  const next = () => {
    if (i >= line.length) {
      show(head);
      show(card, h("p", {}, "이번 묶음을 마쳤습니다."), q.due > total && h("p", {}, h("button", { type: "button", class: "btn", on: { click: () => reviewView(main, extra, skipped) } }, "다음 묶음 보기")), retry());
      return;
    }
    const r = line[i], t = r.target;
    show(head, i < total ? `${total}개 가운데 ${i + 1}번째` : "아까 놓친 것을 한 번 더 봅니다", r.reason === "오답" && ", 틀렸던 조문");
    const back = h("div", {});
    const open = h("button", { type: "button", class: "btn main wide", on: { click: () => flip() } }, "펼쳐 보기");
    show(card, r.cue ? h("p", { class: "cue" }, r.cue) : h("p", { class: "cue" }, h("strong", {}, name(t)), sub(t) && h("span", { class: "cname" }, sub(t))),
      h("p", { class: "meta" }, r.cue ? "어느 조문인지, 요건과 효과가 무엇인지 떠올린 뒤 펼치세요." : "요건, 효과, 예외를 떠올린 뒤 펼치세요."), back, open);
    const flip = async () => {
      open.disabled = true;
      try {
        if (t.type === "article") {
          const a = await get("/api/article", { law: t.law, sort: t.sort });
          show(back, h("h2", {}, h("a", { href: href(t) }, `${t.law} ${a.article}${a.title ? ` ${a.title}` : ""}`)), cautions(a),
            statuteBody(a.paras, { marks: a.mine.highlights }), upcoming(a), a.mine.note && h("div", { class: "note-text" }, a.mine.note.body));
        } else {
          const b = await get("/api/brief", { court: t.court, no: t.case_no, date: t.date });
          show(back, h("h2", {}, h("a", { href: href(t) }, t.case_no)), briefBody(b));
        }
      } catch (e) {
        // 펼치지 못한 것이 뒤의 것까지 막지 않게 한다. 판정은 남기지 않는다
        open.disabled = false;
        show(back, h("p", { class: "warn" }, e.message, " ", h("button", { type: "button", class: "btn", on: { click: () => { if (i < total) skipped.add(r.ref); i++; next(); } } }, "건너뛰기")));
        return;
      }
      const grade = (g, label) => h("button", { type: "button", class: "btn", on: { click: () => judge(g) } }, label);
      open.replaceWith(h("div", { class: "grades" }, grade("again", "다시 보기"), grade("unsure", "애매함"), grade("sure", "확실함")),
        h("p", { class: "meta" }, "요건 하나라도 빠졌거나 보고 나서야 떠올랐다면 ‘다시 보기’입니다."));
    };
    const judge = async (g) => {
      for (const b of card.querySelectorAll(".grades button")) b.disabled = true;
      let res;
      try { res = await send("POST", "/api/review/grade", { ref: r.ref, grade: g }); } catch (e) {
        for (const b of card.querySelectorAll(".grades button")) b.disabled = false;
        toast(e.message); return;
      }
      skipped.delete(r.ref);
      const requeued = g === "again" && !again.has(r.ref) && !res.paused;
      if (requeued) { again.add(r.ref); line.push(r); }
      const here = i++;
      toast(res.paused ? "네 번 놓쳐서 멈췄습니다. 아래 목록에서 다시 넣을 수 있습니다." : `다음은 ${day(res.due_on)}`, { label: "되돌리기", run: async () => {
        try { await send("POST", "/api/review/undo", { log_id: res.log_id, ref: r.ref }); if (requeued) { line.splice(line.lastIndexOf(r), 1); again.delete(r.ref); } i = here; next(); } catch (e) { toast(e.message); }
      } });
      next();
      card.scrollIntoView({ block: "nearest" });
    };
  };
  next();
}
