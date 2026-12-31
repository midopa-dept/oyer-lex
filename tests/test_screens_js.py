"""web/ 의 화면 코드를 작은 가짜 DOM 에 붙여 통째로 돌린다. 답은 시험용 서버가 실제로 준 JSON 이다. 실행기는 test_reader_js 와 같다."""
import json
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from urllib.parse import quote, urlencode

from unittest import mock

from support import EVIL, ROOT, TODAY, ServerCase, build_index, make_archive
from test_constitutional import COURT, TABLE, TURNS, small
from test_reader_js import engine
import constitutional
from study_db import DAILY_CAP

NEXT, LAST = "2027-03-01", 999999999
LAPSED, PENDING = "시행일 경과 · 최신 원문 확인", "시행 예정"

DOM = r"""
const out = typeof print === "function" ? print : console.log;
const W = globalThis;
class Node {
  parent = null;
  get root() { let n = this; while (n.parent) n = n.parent; return n; }
  get isConnected() { return this.root === document.documentElement; }
  get parentElement() { return this.parent; }
  before(...k) { const p = this.parent, had = p.childNodes.length; p.append(...k); p.childNodes.splice(p.childNodes.indexOf(this), 0, ...p.childNodes.splice(had)); }
  remove() { if (this.parent) { this.parent.childNodes.splice(this.parent.childNodes.indexOf(this), 1); this.parent = null; } }
}
class Text extends Node { constructor(t) { super(); this.data = t; } get textContent() { return this.data; } }
// 선택자는 화면 코드가 쓰는 꼴만 안다: 이름, .반, #이름표, [속성], [속성="값"], [속성^="값"], 빈칸, ' > ', 쉼표
const simple = (s) => (el) => [...s.matchAll(/^[a-z][a-z0-9]*|\.[\w-]+|#[\w-]+|\[[^\]]+\]|:scope/g)].every(([t]) => {
  if (t[0] === ".") return el.className.split(" ").includes(t.slice(1));
  if (t[0] === "#") return el.getAttribute("id") === t.slice(1);
  if (t[0] !== "[") return el.tagName === t;
  const [, k, op, v] = /^\[([\w-]+)(?:(\^?=)"([^"]*)")?\]$/.exec(t);
  const got = el.getAttribute(k);
  return got !== null && (!op || (op === "=" ? got === v : got.startsWith(v)));
});
function matches(el, selector, scope) {
  return selector.split(/\s*,\s*/).some((one) => {
    const steps = one.replace(/\s*>\s*/g, " > ").trim().split(/\s+/);
    const walk = (n, i) => {
      if (steps[i] === ":scope") return n === scope;
      if (!simple(steps[i])(n)) return false;
      if (i === 0) return true;
      if (steps[i - 1] === ">") return !!n.parent && walk(n.parent, i - 2);
      for (let p = n.parent; p; p = p.parent) if (walk(p, i - 1)) return true;
      return false;
    };
    return walk(el, steps.length - 1);
  });
}
class Element extends Node {
  constructor(tag) {
    super();
    Object.assign(this, { tagName: tag, childNodes: [], attrs: {}, listeners: {}, className: "", hidden: false, value: "", scrollTop: 0, style: {} });
    this.dataset = new Proxy({}, {
      set: (_, k, v) => { this.attrs[`data-${k}`] = String(v); return true; }, get: (_, k) => this.attrs[`data-${String(k)}`],
      deleteProperty: (_, k) => delete this.attrs[`data-${k}`] });
    this.classList = { contains: (c) => this.className.split(" ").includes(c), add: (c) => { this.classList.remove(c); this.className += ` ${c}`; },
      remove: (c) => { this.className = this.className.split(" ").filter((x) => x !== c).join(" "); }, toggle: (c, on) => this.classList[on ? "add" : "remove"](c) };
  }
  get textContent() { return this.childNodes.map((n) => n.textContent).join(""); }
  set textContent(t) { this.replaceChildren(new Text(t)); }
  get children() { return this.childNodes.filter((n) => n instanceof Element); }
  get nextElementSibling() { const c = this.parent?.children || []; return c[c.indexOf(this) + 1] || null; }
  get previousElementSibling() { const c = this.parent?.children || []; return c[c.indexOf(this) - 1] || null; }
  get open() { return "open" in this.attrs; }
  set open(on) { const was = this.open; if (on) this.attrs.open = ""; else delete this.attrs.open; if (was !== !!on && this.tagName === "details") this.fire("toggle"); }
  setAttribute(k, v) { if (k === "class") this.className = v; else this.attrs[k] = String(v); }
  getAttribute(k) { return k === "class" ? this.className : this.attrs[k] ?? null; }
  removeAttribute(k) { delete this.attrs[k]; }
  put(at, kids) { for (const k of kids) { k.remove(); k.parent = this; this.childNodes.splice(at++, 0, k); } }
  append(...k) { this.put(this.childNodes.length, k); }
  prepend(...k) { this.put(0, k); }
  replaceWith(...k) { this.before(...k); this.remove(); }
  after(...k) { this.parent.put(this.parent.childNodes.indexOf(this) + 1, k); }
  insertBefore(k, ref) { this.put(ref ? this.childNodes.indexOf(ref) : this.childNodes.length, [k]); return k; }
  replaceChildren(...k) { for (const n of [...this.childNodes]) n.remove(); this.append(...k); }
  *walk() { for (const c of this.children) { yield c; yield* c.walk(); } }
  querySelectorAll(s) { return [...this.walk()].filter((x) => matches(x, s, this)); }
  querySelector(s) { return this.querySelectorAll(s)[0] || null; }
  closest(s) { for (let n = this; n; n = n.parent) if (matches(n, s)) return n; return null; }
  addEventListener(n, f) { (this.listeners[n] ||= []).push(f); }
  fire(n, more = {}) { const e = { type: n, target: this, currentTarget: this, preventDefault() {}, ...more }; return Promise.all((this.listeners[n] || []).map((f) => f(e))); }
  click() { return this.fire("click"); }
  focus() {} blur() {} scrollIntoView() {}
  showModal() { this.open = true; } show() { this.open = true; } close() { this.open = false; this.fire("close"); }
  // 줄마다 20px 인 한 단짜리 배치
  get offsetHeight() { return this.children.reduce((n, c) => n + c.offsetHeight, 0) || 20; }
  get clientHeight() { return this.offsetHeight; }
  get offsetTop() { let y = 0; for (let n = this; n.parent; n = n.parent) for (const c of n.parent.children) { if (c === n) break; y += c.offsetHeight; } return y; }
  getBoundingClientRect() { const top = this.offsetTop - W.scrollY; return { top, bottom: top + this.offsetHeight, height: this.offsetHeight, left: 0, right: 400, width: 400 }; }
}
const listeners = {}, ids = {};
const document = {
  title: "", documentElement: new Element("html"), body: new Element("body"), activeElement: null, visibilityState: "visible",
  createElement: (t) => new Element(t), createElementNS: (_, t) => new Element(t), createTextNode: (t) => new Text(t),
  getElementById(id) { if (!ids[id]) { ids[id] = new Element("div"); ids[id].setAttribute("id", id); this.body.append(ids[id]); } return ids[id]; },
  querySelector(s) { return this.documentElement.querySelector(s); }, querySelectorAll(s) { return this.documentElement.querySelectorAll(s); },
  addEventListener() {}, getSelection: () => null,
};
document.activeElement = document.body;
document.documentElement.append(document.body);
const bar = new Element("header"); bar.className = "top"; document.body.append(bar);
const saved = new Map();
let hash = START;
const calls = [], waits = [];
const pair = (s) => s.split("&").filter(Boolean).map((x) => x.split("=").map((y) => decodeURIComponent(y.replace(/\+/g, " "))));
const put = (k, v) => Object.defineProperty(W, k, { value: v, configurable: true, writable: true });
for (const [k, v] of Object.entries({
  document, Node, window: W, navigator: {}, isSecureContext: false, innerWidth: 400, innerHeight: 800, scrollY: 0,
  history: { replaceState(_, __, to) { hash = to; } },
  location: { origin: "http://127.0.0.1", get hash() { return hash; }, set hash(x) { hash = x[0] === "#" ? x : `#${x}`; waits.push(...(listeners.hashchange || []).map((f) => f())); } },
  localStorage: { getItem: (k) => saved.get(k) ?? null, setItem: (k, v) => saved.set(k, String(v)), removeItem: (k) => saved.delete(k) },
  matchMedia: () => ({ matches: false, addEventListener() {} }),
  IntersectionObserver: class { observe() {} disconnect() {} },
  requestAnimationFrame() {}, setTimeout: () => 0, clearTimeout() {},
  addEventListener: (n, f) => { (listeners[n] ||= []).push(f); }, removeEventListener: (n, f) => { listeners[n] = (listeners[n] || []).filter((x) => x !== f); },
  scrollTo(_, y) { W.scrollY = Math.max(0, y); }, scrollBy(_, y) { W.scrollY = Math.max(0, W.scrollY + y); },
  AbortController: class { signal = {}; abort() {} },
  URLSearchParams: class { m = []; set(k, v) { this.m.push([k, String(v)]); } toString() { return this.m.map((x) => x.map(encodeURIComponent).join("=")).join("&"); } },
  async fetch(path, init) {
    const [p, q = ""] = path.split("?");
    const params = pair(q).filter(([k]) => !(p === "/api/search" && k === "law")).sort().map((x) => x.join("="));
    const key = [decodeURIComponent(p), ...params].join(" ");
    calls.push(key);
    const [status, body] = (init.method || "GET") === "GET" ? ANSWERS[key] || [500, { error: `시험에 없는 물음: ${key}` }] : [200, {}];
    return { ok: status === 200, status, headers: { get: () => null }, json: async () => JSON.parse(JSON.stringify(body)) };
  },
})) put(k, v);
const rest = async () => { for (let i = 0; i < 400; i++) await null; await Promise.all(waits.splice(0)); for (let i = 0; i < 400; i++) await null; };
const visit = async (to) => { location.hash = to; await rest(); return document.getElementById("main"); };
const say = (name, value) => out(JSON.stringify([name, value]));
"""

SCRIPT = r"""
await import("./theme.js");
await import("./app.js");
await rest();
const $ = (id) => document.getElementById(id);
const shows = (el, s) => [...el.querySelectorAll(s)].map((x) => x.textContent);

// 찾기 화면의 바로 보기
for (const [name, text] of [["pending", "앞날법 2의2"], ["live", "앞날법 3"], ["lapsed", "끊긴 법 2"]]) {
  const box = (await visit(`#/s/${encodeURIComponent(text)}`)).querySelector(".direct");
  say(`preview ${name}`, { badges: shows(box, ".badge"), text: box.textContent });
}

// Enter
const enter = async (mode, text) => { lexView.set("mode", mode); await visit("#/s/"); $("q").value = text; await $("search").fire("submit"); await rest(); return location.hash; };
for (const mode of ["one", "read"]) for (const text of ["앞날법 2의2", "앞날법 9", "앞날법 3"]) say(`enter ${mode} ${text}`, decodeURIComponent(await enter(mode, text)));
await enter("read", "앞날법 9");
say("opened", { head: $("main").querySelector("h1").textContent, badges: shows($("main"), ".badge") });

// 연속 통독의 주소로 바로 들어왔을 때
const land = async (to) => {
  $("toast").replaceChildren();
  const main = await visit(to), warn = main.querySelector(".stream").querySelector(".warn");
  const at = warn || main.querySelector(".art");
  const head = main.querySelector(".crumb").offsetHeight + bar.offsetHeight;
  return { warn: warn && warn.textContent, link: warn?.querySelector("a") ? decodeURIComponent(warn.querySelector("a").getAttribute("href")) : null,
    before: warn?.nextElementSibling?.dataset.sort ?? null, on: main.querySelector(".crumb-path").querySelector("b").textContent,
    seen: at.getBoundingClientRect().top >= 0 && at.getBoundingClientRect().top <= head + 20, toast: $("toast").textContent };
};
const L = encodeURIComponent("앞날법");
say("read middle", await land(`#/read/${L}/202`));
say("read end", await land(`#/read/${L}/900`));
say("read absent", await land(`#/read/${L}/205`));
say("read present", await land(`#/read/${L}/300`));
say("read outside", await land(`#/read/${L}/400/100-300`));
saved.set("pos:앞날법", "202:35");
say("read resumed on pending", await land(`#/read/${L}/0`));
saved.set("pos:앞날법", "300:0");
say("read resumed", await land(`#/read/${L}/0`));

// 연속 통독 안에서 번호로 옮기기
for (const text of ["2의2", "9", "2의5", "77"]) {
  await visit(`#/read/${L}/100`);
  $("toast").replaceChildren();
  $("main").querySelector("input").value = text;
  await $("main").querySelector("form").fire("submit");
  await rest();
  say(`jump ${text}`, { toast: $("toast").querySelector("span").textContent, button: shows($("toast"), "button")[0] || null, on: $("main").querySelector(".crumb-path").querySelector("b").textContent });
}

// 준용 대조
const page = await visit(`#/a/${encodeURIComponent("대조법")}/100`);
const chip = page.querySelectorAll(".chip").find((x) => x.textContent === "준용 대조");
say("parent badges", shows(page, ".badge"));
await chip.click();
await rest();
const slot = page.querySelector(".slot");
const items = () => slot.querySelectorAll(".peek-item").map((x) => [x.querySelector("h4").querySelector("a").textContent, shows(x.querySelector("h4"), ".badge")]);
say("borrowed at once", items());
for (const d of slot.querySelectorAll("details")) d.open = true;
await rest();
say("borrowed all", items());

// 이 조문을 부르는 조문
await visit(`#/a/${encodeURIComponent("앞날법")}/100`);
await $("main").querySelectorAll(".chip").find((x) => x.textContent.startsWith("이 조문을 부르는 조문")).click();
await rest();
say("callers", $("sheet").querySelectorAll(".row-link").map((x) => [x.querySelector("strong").textContent, shows(x, ".badge")]));
"""


@unittest.skipUnless(engine(), "JavaScript 실행기가 없다")
class Screens(ServerCase):
    """2027-02-05 에 읽는다. '끊긴 법' 은 그날 끝났고, '앞날법' 의 두 조문은 3월에 시행된다."""
    legal_today = staticmethod(lambda: "2027-02-05")
    seen: dict = {}

    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory(prefix="oyer-lex-")
        cls.addClassCleanup(tmp.cleanup)
        cls.archive, cls.index = Path(tmp.name) / "a.db", Path(tmp.name) / "ix.sqlite"
        make_archive(cls.archive)
        db = sqlite3.connect(cls.archive)
        db.executemany("INSERT INTO statutes VALUES(?,?,?,NULL)", [(21, "앞날법", "법률"), (22, "끊긴 법", "법률"), (23, "대조법", "법률")])
        rows = [(21, f"제{n}조", n * 100, "보기", f"제{n}조(보기) 지금 시행 중인 {n}번 글이다.", "2020-01-01", None) for n in range(1, 5)]
        rows += [(21, "제2조의2", 202, "가운데", "제2조의2(가운데) 가운데에 생길 글이다.", NEXT, None), (21, "제9조", 900, "끝", "제9조(끝) 맨 끝에 생길 글이다.", NEXT, None)]
        rows += [(22, f"제{n}조", n * 100, "옛것", f"제{n}조(옛것) 끊긴 {n}번 글이다.", "2020-01-01", "2027-02-05") for n in range(1, 9)]
        rows += [(22, "제9조", 900, "부름", "제9조(부름) 「앞날법」 제1조를 준용한다.", "2020-01-01", "2027-02-05"),
                 (23, "제1조", 100, "준용", "제1조(준용) 「끊긴 법」 제1조, 제2조, 「앞날법」 제1조, 「끊긴 법」 제4조 및 제5조부터 제7조까지의 규정을 준용한다.", "2020-01-01", None)]
        db.executemany("INSERT INTO statute_versions VALUES(?,?,?,?,?,'1','제정',?,?)", rows)
        db.commit()
        db.close()
        build_index.build(cls.archive, cls.index, TODAY, say=lambda *_: None)

    def setUp(self):
        super().setUp()
        if self.seen:
            return
        ask = [("/api/home", {}), ("/api/backrefs", {"law": "앞날법", "sort": 100})]
        ask += [("/api/search", {"q": q}) for q in ("앞날법 2의2", "앞날법 9", "앞날법 3", "끊긴 법 2")]
        ask += [("/api/law", {"name": x}) for x in ("앞날법", "대조법", "끊긴 법")]
        ask += [("/api/article", {"law": "앞날법", "sort": s}) for s in (100, 202, 205, 300, 400, 900, 7700)] + [("/api/article", {"law": "대조법", "sort": 100})]
        ask += [("/api/law/앞날법/stream", {"limit": 20, "to_sort": hi, "from_sort": s}) for hi in (LAST, 300) for s in (0, 100, 202, 205, 300, 400, 900, 7700)]
        ask += [("/api/law/앞날법/stream", {"limit": 20, "to_sort": hi, "from_sort": lo, "back": 1}) for lo, hi in ((0, LAST), (100, 300))]
        peeks = [("끊긴 법", 100), ("끊긴 법", 200), ("앞날법", 100), ("끊긴 법", 400), ("끊긴 법", 500, 700)]
        ask += [("/api/peek", dict(zip(("law", "sort", "to"), p))) for p in peeks]
        answers = {}
        for path, p in ask:
            r = self.get(quote(path), **p)
            answers[" ".join([path, *sorted(f"{k}={v}" for k, v in p.items())])] = [r.status, r.json]
        with tempfile.TemporaryDirectory(prefix="oyer-lex-") as tmp:
            for f in (ROOT / "web").glob("*.js"):
                shutil.copyfile(f, Path(tmp) / f.name)
            (Path(tmp) / "package.json").write_text('{"type": "module"}', "utf-8")
            (Path(tmp) / "main.js").write_text(f'const START = "#/s/", ANSWERS = {json.dumps(answers)};\n{DOM}\n{SCRIPT}', "utf-8")
            run = subprocess.run([*engine(), "main.js"], cwd=tmp, capture_output=True, encoding="utf-8", timeout=60)
        type(self).seen = dict(json.loads(x) for x in run.stdout.splitlines() if x.startswith("["))
        type(self).report = f"rc={run.returncode}\n{run.stdout}\n{run.stderr}"

    def look(self, name):
        self.assertIn(name, self.seen, self.report)
        return self.seen[name]

    def test_preview_tells_when_a_future_article_starts(self):
        p = self.look("preview pending")
        self.assertEqual(p["badges"], [PENDING])
        self.assertIn("아래는 2027. 3. 1.부터 시행될 글입니다. 지금 시행 중인 글은 이 색인에 없습니다.", p["text"])
        self.assertNotIn("아직 시행 전", p["text"])                        # 전부터 있던 조문일 수 있다
        self.assertIn("가운데에 생길 글", p["text"])
        self.assertEqual(self.look("preview live")["badges"], [])
        self.assertEqual(self.look("preview lapsed")["badges"], [LAPSED])

    def test_enter_opens_a_future_article_by_itself_in_both_modes(self):
        for mode, live in (("one", "#/a/앞날법/300"), ("read", "#/read/앞날법/300")):
            self.assertEqual(self.look(f"enter {mode} 앞날법 2의2"), "#/a/앞날법/202")
            self.assertEqual(self.look(f"enter {mode} 앞날법 9"), "#/a/앞날법/900")
            self.assertEqual(self.look(f"enter {mode} 앞날법 3"), live)
        self.assertEqual(self.look("opened"), {"head": "제9조끝", "badges": [PENDING]})

    def test_reading_from_a_future_article_says_so(self):
        for name, no, sort, near in (("read middle", "제2조의2", 202, 300), ("read end", "제9조", 900, 400), ("read resumed on pending", "제2조의2", 202, 300)):
            with self.subTest(name):
                r = self.look(name)
                self.assertIn(f"{no}는 아직 시행 전이라 연속 통독에 없습니다. 2027. 3. 1.부터 시행합니다.", r["warn"])
                self.assertEqual((r["link"], r["before"], r["on"]), (f"#/a/앞날법/{sort}", str(near), f"제{near // 100}조"))
                self.assertEqual((r["seen"], r["toast"]), (True, ""))

    def test_reading_from_an_absent_article_says_so(self):
        r = self.look("read absent")
        self.assertIn("제2조의5는 시행 중인 조문에 없습니다.", r["warn"])
        self.assertEqual((r["link"], r["before"], r["seen"]), (None, "300", True))

    def test_reading_from_a_present_article_has_no_notice(self):
        self.assertEqual([self.look("read present")[k] for k in ("warn", "on", "seen")], [None, "제3조", True])
        r = self.look("read resumed")
        self.assertEqual((r["warn"], r["on"]), (None, "제3조"))
        self.assertIn("읽던 제3조부터 엽니다.", r["toast"])

    def test_reading_outside_the_chosen_range_says_so(self):
        r = self.look("read outside")
        self.assertIn("제4조는 고른 범위에 없습니다.", r["warn"])

    def test_jump_to_a_future_or_absent_article_says_so(self):
        for text, word, button, on in (("2의2", "제2조의2는 아직 시행 전", "한 조문으로 보기", "제3조"), ("9", "제9조는 아직 시행 전", "한 조문으로 보기", "제1조"),
                                       ("2의5", "그 번호의 조문이 없어 제3조로", None, "제3조"), ("77", "그 뒤에는 조문이 없습니다.", None, "제1조")):
            with self.subTest(text):
                r = self.look(f"jump {text}")
                self.assertIn(word, r["toast"])
                self.assertEqual((r["button"], r["on"]), (button, on))

    def test_review_goes_past_what_is_gone_and_warns(self):
        """자료에서 없어진 조문이 앞의 것을 막지 않고, 펼친 글에는 조문 화면과 같은 알림이 붙는다."""
        lost, ahead, over, live = "a:없는 법:100", "a:앞날법:202", "a:끊긴 법:200", "a:앞날법:300"
        for ref in (lost, ahead, over, live):
            self.ok("PUT", "/api/review-item", {"ref": ref, "cue": f"단서 {ref}"}) if ref != lost else self.app.study.add_review(lost, cue="단서 없는 것")
            self.app.study.put_note(ref, f"메모 {ref}", None)
        self.day[0] += timedelta(1)
        q = self.ok("GET", "/api/review")
        self.assertEqual((q["due"], [r["ref"] for r in q["gone"]]), (3, [lost]))
        self.assertEqual({r["ref"]: r["target"]["not_yet"] for r in q["items"]}, {ahead: NEXT, over: None, live: None})
        self.assertEqual(self.ok("GET", "/api/home")["due"], 3)
        mine = {r["ref"]: r["target"] for r in self.ok("GET", "/api/mine")["notes"]}
        self.assertEqual({k: (v["gone"], v["not_yet"], v["title"]) for k, v in mine.items()},
                         {lost: (True, None, None), ahead: (False, NEXT, "가운데"), over: (False, None, "옛것"), live: (False, None, "보기")})
        text = self.get("/api/export.md").body.decode()
        for want in (f"## 앞날법 제2조의2(가운데) [{NEXT} 시행 예정]", "## 없는 법 제1조 [지금 자료에 없음]", "## 앞날법 제3조(보기)\n"):
            self.assertIn(want, text)
        law = {"repealed_on": "2027-01-31", "upcoming": {"effective_from": NEXT, "paras": [{"text": "바뀔 글이다."}], "reviews": []}}
        answers = {"/api/review": [200, q], "/api/mine": [200, self.ok("GET", "/api/mine")], "/api/home": [200, self.ok("GET", "/api/home")]}
        for r in q["items"]:
            t = r["target"]
            a = self.ok("GET", f"/api/article?{urlencode({'law': t['law'], 'sort': t['sort']})}")
            answers[f"/api/article law={t['law']} sort={t['sort']}"] = [200, {**a, **law} if r["ref"] == live else a]
        answers[f"/api/article law=앞날법 sort=202"] = [404, {"error": "그 조문이 색인에 없습니다."}] if self.broken else answers["/api/article law=앞날법 sort=202"]
        script = r"""
await import("./theme.js"); await import("./app.js"); await rest();
const texts = (el, s) => [...el.querySelectorAll(s)].map((x) => x.textContent);
const press = async (el, word) => { const b = el.querySelectorAll("button").find((x) => x.textContent === word); if (!b) throw new Error(word); await b.click(); await rest(); };
say("notes", texts(await visit("#/mine/notes"), ".tlink"));
const m = await visit("#/review");
say("gone", { fold: texts(m, "summary"), rows: texts(m, "li") });
const seen = [];
for (let i = 0; i < 3; i++) {
  const card = m.querySelector(".card"), cue = card.querySelector(".cue").textContent;
  await press(card, "펼쳐 보기");
  seen.push([cue, { warn: texts(card, ".warn"), badges: texts(card, ".badge"), folds: texts(card, "summary"), text: card.textContent, skip: texts(card, "button").includes("건너뛰기") }]);
  await press(card, texts(card, "button").includes("건너뛰기") ? "건너뛰기" : "확실함");
}
say("cards", seen);
say("end", m.querySelector(".card").textContent);
await press(m, "복습에서 빼기");
say("sent", { calls: calls.filter((x) => /review/.test(x)), rows: texts(m, "li") });
"""
        with tempfile.TemporaryDirectory(prefix="oyer-lex-") as tmp:
            for f in (ROOT / "web").glob("*.js"):
                shutil.copyfile(f, Path(tmp) / f.name)
            (Path(tmp) / "package.json").write_text('{"type": "module"}', "utf-8")
            (Path(tmp) / "main.js").write_text(f'const START = "#/s/", ANSWERS = {json.dumps(answers)};\n{DOM}\n{script}', "utf-8")
            run = subprocess.run([*engine(), "main.js"], cwd=tmp, capture_output=True, encoding="utf-8", timeout=60)
        seen = dict(json.loads(x) for x in run.stdout.splitlines() if x.startswith("["))
        self.assertIn("sent", seen, run.stdout + run.stderr)
        self.assertIn("없는 법 제1조색인에 없음", seen["notes"])
        self.assertIn("앞날법 제2조의2가운데2027. 3. 1. 시행 예정", seen["notes"])
        self.assertEqual(seen["gone"]["fold"], ["지금 자료에 없는 것 1개"])
        self.assertIn("단서 없는 것", seen["gone"]["rows"][0])
        cards = {k.split(":")[1] + k.split(":")[2]: v for k, v in seen["cards"]}
        self.assertEqual(len(cards), 3)
        self.assertIn(LAPSED, cards["끊긴 법200"]["badges"])
        self.assertIn("전까지 시행된 글입니다.", cards["끊긴 법200"]["text"])
        self.assertIn("2027. 1. 31.에 폐지되었습니다.", cards["앞날법300"]["warn"][0])
        self.assertEqual(cards["앞날법300"]["folds"], ["2027. 3. 1.부터 바뀌는 조문"])
        self.assertIn("이번 묶음을 마쳤습니다.", seen["end"])
        pending = cards["앞날법202"]
        if self.broken:
            self.assertEqual((pending["skip"], pending["warn"]), (True, ["그 조문이 색인에 없습니다. 건너뛰기"]))
        else:
            self.assertEqual((pending["skip"], pending["badges"]), (False, [PENDING]))
        self.assertEqual(seen["sent"]["rows"], [])
        self.assertEqual(seen["sent"]["calls"].count("/api/review/grade"), 2 if self.broken else 3)

    broken = False

    def test_skipping_reaches_the_next_batch(self):
        """한 묶음에 한 장뿐이고 그것이 펼쳐지지 않아도, 건너뛰면 다음 묶음에서 뒤의 카드가 나온다."""
        bad, good = "a:앞날법:200", "a:앞날법:300"
        for ref in (bad, good):
            self.ok("PUT", "/api/review-item", {"ref": ref})
        self.day[0] += timedelta(1)
        with self.app.study._tx() as c:
            c.executemany("INSERT INTO review_log(ref,grade,day,at,before) VALUES(?,'sure',?,'','{}')", [(f"a:민법:{n}", self.day[0].isoformat()) for n in range(100, 100 + DAILY_CAP - 1)])
        ask = lambda *skip: self.ok("GET", f"/api/review?{urlencode({'skip': chr(10).join(skip)})}")  # noqa: E731
        first = self.ok("GET", "/api/review")
        self.assertEqual(([r["ref"] for r in first["items"]], first["due"]), ([bad], 2))
        art = {s: self.ok("GET", f"/api/article?{urlencode({'law': '앞날법', 'sort': s})}") for s in (300,)}
        answers = {"/api/home": [200, self.ok("GET", "/api/home")], "/api/review": [200, first], f"/api/review skip={bad}": [200, ask(bad)], f"/api/review skip={bad}\n{good}": [200, ask(bad, good)],
                   "/api/article law=앞날법 sort=200": [404, {"error": "읽지 못했습니다."}], "/api/article law=앞날법 sort=300": [200, art[300]]}
        script = r"""
await import("./theme.js"); await import("./app.js"); await rest();
const m = await visit("#/review"), seen = [];
const press = async (word) => { const b = m.querySelectorAll("button").find((x) => x.textContent === word); if (!b) throw new Error(`${word} 없음: ${m.textContent}`); await b.click(); await rest(); };
const card = () => m.querySelector(".cue").textContent;
seen.push(card()); await press("펼쳐 보기"); await press("건너뛰기"); seen.push(m.querySelector(".card").textContent);
await press("다음 묶음 보기"); seen.push(card()); await press("펼쳐 보기"); seen.push(m.querySelectorAll("button").map((x) => x.textContent)); await press("확실함");
seen.push(m.querySelector(".card").textContent); await press("다시 해 보기"); seen.push(card());
say("walk", seen); say("graded", calls.filter((x) => x === "/api/review/grade").length);
"""
        with tempfile.TemporaryDirectory(prefix="oyer-lex-") as tmp:
            for f in (ROOT / "web").glob("*.js"):
                shutil.copyfile(f, Path(tmp) / f.name)
            (Path(tmp) / "package.json").write_text('{"type": "module"}', "utf-8")
            (Path(tmp) / "main.js").write_text(f'const START = "#/s/", ANSWERS = {json.dumps(answers)};\n{DOM}\n{script}', "utf-8")
            run = subprocess.run([*engine(), "main.js"], cwd=tmp, capture_output=True, encoding="utf-8", timeout=60)
        seen = dict(json.loads(x) for x in run.stdout.splitlines() if x.startswith("["))
        self.assertIn("graded", seen, run.stdout + run.stderr)
        a, end, b, buttons, last, again = seen["walk"]
        self.assertIn("제2조", a)
        self.assertIn("건너뛴 것이 1개", end)
        self.assertIn("제3조", b)
        self.assertNotIn("건너뛰기", buttons)
        self.assertIn("건너뛴 것이 1개", last)
        self.assertNotIn("다음 묶음 보기", last)
        self.assertIn("제2조", again)
        self.assertEqual(seen["graded"], 1)

    def test_a_card_that_fails_to_open_can_be_skipped(self):
        self.broken = True
        self.test_review_goes_past_what_is_gone_and_warns()

    def test_every_borrowed_article_carries_the_lapsed_badge(self):
        self.assertEqual(self.look("parent badges"), [])
        at_once = [["끊긴 법 제1조 옛것", [LAPSED]], ["끊긴 법 제2조 옛것", [LAPSED]], ["앞날법 제1조 보기", []]]
        self.assertEqual(self.look("borrowed at once"), at_once)
        self.assertEqual(self.look("borrowed all"), at_once + [[f"끊긴 법 제{n}조 옛것", [LAPSED]] for n in (4, 5, 6, 7)])

    def test_lapsed_callers_carry_the_badge(self):
        self.assertEqual(self.look("callers"), [["끊긴 법 제9조", [LAPSED]], ["대조법 제1조", []]])



@unittest.skipUnless(engine(), "JavaScript 실행기가 없다")
class Marks(ServerCase):
    """위헌·헌법불합치 표시, 앞날의 글, 판결문의 출처가 화면에 나오는 자리와 말."""
    legal_today = staticmethod(lambda: TODAY)

    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory(prefix="oyer-lex-")
        cls.addClassCleanup(tmp.cleanup)
        cls.archive, cls.index = small(Path(tmp.name))
        old, new = constitutional._read_reversed(TURNS)
        for name, value in (("REVIEWS", constitutional._read_reviews(TABLE)), ("REVERSED", old), ("REVERSES", new)):
            p = mock.patch.object(constitutional, name, value)
            p.start()
            cls.addClassCleanup(p.stop)

    def test_what_the_screens_say(self):
        case = {"court": COURT, "no": "2004헌마5", "date": "2004-05-01"}
        asks = [("/api/home", {}), ("/api/article", {"law": "민법", "sort": 500}), ("/api/article", {"law": "민법", "sort": 702}), ("/api/article", {"law": "민법", "sort": 300}),
                ("/api/article", {"law": "민법", "sort": 400}), ("/api/law", {"name": "민법"}), ("/api/search", {"q": "벌금"}), ("/api/search", {"q": "민법 5"}), ("/api/decision", case),
                ("/api/decision", {"court": "대법원", "no": "2001다10", "date": "2001-05-01"})]
        answers = {" ".join([p, *sorted(f"{k}={v}" for k, v in a.items())]): [200, self.ok("GET", f"{p}?{urlencode(a)}")] for p, a in asks}
        script = r"""
await import("./theme.js"); await import("./app.js"); await rest();
const texts = (el, s) => [...el.querySelectorAll(s)].map((x) => x.textContent);
const C = encodeURIComponent;
for (const sort of [500, 702, 300, 400]) {
  const m = await visit(`#/a/${C("민법")}/${sort}`), box = m.querySelector(".review");
  say(`article ${sort}`, { box: box && box.textContent, badge: box && texts(box, ".badge"), link: box?.querySelector("a") ? decodeURIComponent(box.querySelector("a").getAttribute("href")) : null, warn: texts(m, ".warn"), text: m.textContent });
}
say("list", texts(await visit(`#/s/${C("벌금")}`), ".badge"));
say("direct", texts(await visit(`#/s/${C("민법 5")}`), ".review"));
say("toc", texts(await visit(`#/law/${C("민법")}`), ".badge"));
for (const [name, to] of [["cc", ["헌법재판소", "2004헌마5", "2004-05-01"]], ["sc", ["대법원", "2001다10", "2001-05-01"]]]) {
  const m = await visit(`#/case/${to.map(C).join("/")}`);
  say(name, { source: texts(m, ".source"), text: m.textContent });
}
const front = await visit("#/");
say("about", front.textContent);
say("every", [...front.querySelectorAll(".every")].map((x) => [x.getAttribute("href"), x.textContent]));
const { pendingNote, reviewNote } = await import("./dom.js");
const was = { not_yet: true, effective_from: "2027-01-01" };
say("pending", [{ effective_from: "2024-10-22", amended: "2012-02-01" }, { effective_from: null, amended: "2012-02-01" }, { effective_from: null, amended: null }, undefined].map((before) => pendingNote({ ...was, before }).textContent));
say("no note", [pendingNote({ not_yet: false }), reviewNote({ reviews: [] }), reviewNote({})].map((x) => !x));
const bad = reviewNote({ reviews: [{ label: BAD, cases: [BAD], date: "2020-01-01", says: BAD, note: BAD, aside: BAD, decision: null }] });
say("evil", { tags: [...new Set([...bad.walk()].map((x) => x.tagName))], count: bad.textContent.split(BAD).length - 1 });
""".replace("BAD", json.dumps(EVIL))
        with tempfile.TemporaryDirectory(prefix="oyer-lex-") as tmp:
            for f in (ROOT / "web").glob("*.js"):
                shutil.copyfile(f, Path(tmp) / f.name)
            (Path(tmp) / "package.json").write_text('{"type": "module"}', "utf-8")
            (Path(tmp) / "main.js").write_text(f'const START = "#/s/", ANSWERS = {json.dumps(answers)};\n{DOM}\n{script}', "utf-8")
            run = subprocess.run([*engine(), "main.js"], cwd=tmp, capture_output=True, encoding="utf-8", timeout=60)
        seen = dict(json.loads(x) for x in run.stdout.splitlines() if x.startswith("["))
        self.assertIn("evil", seen, run.stdout + run.stderr)
        a = seen["article 500"]
        self.assertEqual(a["badge"], ["헌법불합치 결정"])
        for want in ("헌법재판소 2019. 5. 1. 2019헌바4, 2019헌가5", "2027. 6. 30.을 시한으로 계속 적용됩니다", "‘벌금’에 관한 부분은 헌법에 합치되지 아니한다."):
            self.assertIn(want, a["box"])
        self.assertTrue(a["link"].startswith("#/case/헌법재판소/2019헌바4"), a["link"])
        self.assertLess(a["text"].index("헌법불합치 결정"), a["text"].index("금지한 것을 한 사람은"))        # 글보다 먼저 읽힌다
        later = seen["article 702"]
        self.assertEqual(later["badge"], ["결정 뒤 글이 바뀜"])
        self.assertIn("덧붙이는 말이다.", later["box"])
        self.assertIsNone(seen["article 300"]["box"])
        self.assertIn("헌법불합치", seen["list"])
        self.assertEqual(len(seen["direct"]), 1)
        self.assertEqual(seen["toc"].count("헌법불합치"), 2)
        self.assertIn("시행 예정", seen["article 400"]["warn"][0])
        self.assertIn("mosshoon/korean-constitutional-decisions(CC BY 4.0)", seen["cc"]["source"][0])
        self.assertIn("변경", seen["cc"]["text"])
        self.assertIn("legalize-kr/precedent-kr", seen["sc"]["source"][0])
        self.assertNotIn("mosshoon", seen["sc"]["source"][0])
        for x in ("cc", "sc"):
            self.assertIn("DATA_LICENSE.md", seen[x]["source"][0])
        self.assertIn("AGPL-3.0-or-later", seen["about"])
        kinds = {x["kind"]: x["count"] for x in answers["/api/home"][1]["kinds"]}
        (to, said), = seen["every"]
        self.assertEqual(to, "#/laws")
        self.assertTrue(said.startswith(f"법령 {sum(kinds.values()):,}개 전체 보기"), said)
        for kind, n in kinds.items():
            self.assertIn(f"{kind} {n:,}", said)
        known, dated, new, unknown = seen["pending"]
        self.assertIn("전부터 있던 조문이며, 앞의 글(2024. 10. 22. 시행)은 개정 이력에 있습니다.", known)
        self.assertIn("2012. 2. 1. 개정 표시가 있어, 지금 적용되는 앞의 글이 따로 있을 수 있습니다.", dated)
        self.assertEqual(new, unknown)
        for x in (known, dated, new):
            self.assertIn("지금 시행 중인 글은 이 색인에 없습니다.", x)
            self.assertNotRegex(x, "아직 시행 전|새로 생")
        self.assertEqual(seen["no note"], [True] * 3)
        self.assertFalse({"img", "script", "iframe"} & set(seen["evil"]["tags"]))
        self.assertEqual(seen["evil"]["count"], 5)


if __name__ == "__main__":
    unittest.main()
