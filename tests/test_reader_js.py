"""web/reader.js 를 가짜 화면과 가짜 서버에 붙여 실제로 돌린다. node 가 없으면 macOS 에 든 jsc 를 쓴다."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from support import ROOT

JSC = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc")


def engine() -> list[str] | None:
    node = shutil.which("node")
    if node and subprocess.run([node, "-v"], capture_output=True, timeout=30, cwd=tempfile.gettempdir()).returncode == 0:
        return [node]
    return [str(JSC), "-m"] if JSC.exists() else None


STUBS = {
    "package.json": '{"type": "module"}',
    "dom.js": """
export class El {
  constructor(tag, props) {
    this.tag = tag; this.props = props || {}; this.kids = []; this.on = { ...this.props.on };
    this.dataset = { ...this.props.data }; this.open = !!this.props.open; this.hidden = false;
    this.classList = { add() {}, remove() {}, toggle() {} };
  }
  append(...k) { this.kids.push(...k); }
  before(...k) { this.kids.push(...k); }
  replaceChildren() { this.kids = []; }
  setAttribute() {}
  querySelector() { return null; }
}
const add = (el, kids) => { for (const k of [kids].flat(Infinity)) if (k !== null && k !== undefined && k !== false && k !== "") el.append(k); return el; };
export const h = (tag, props, ...kids) => add(new El(tag, props), kids);
export const show = (el, ...kids) => { el.replaceChildren(); return add(el, kids); };
const byId = {};
export const $ = (id) => (byId[id] ||= new El("div"));
export const icon = () => new El("svg");
export const quiet = (t) => h("p", {}, t);
export const fail = () => null, toast = () => {}, openSide = () => null, day = (x) => x, caseHref = () => "#";
export const caseRef = (d) => `p:${d.court}:${d.case_no}:${d.date}`;
""",
    "api.js": """
export const log = [];
export const server = { offline: false, decision: null, hold: false, held: [] };
export async function get(path) { return path === "/api/decision" ? server.decision : { items: [], total: 0, hidden: 0, earlier: 0, next: null }; }
export async function send(method, path, body) {
  if (path !== "/api/reading") return {};
  if (server.hold) await new Promise((done, broke) => server.held.push({ done, broke }));
  if (server.offline) throw new Error("offline");
  log.push(body.para);
  return {};
}
""",
    "statute.js": "export const pieces = (t) => t, peek = () => {}, noteBox = () => null, oxItems = () => null;",
    "cases.js": "export const caseBadges = () => null; export const resultBadge = () => null;",
    "main.js": """
import { El } from "./dom.js";
import { server, log } from "./api.js";

const out = typeof print === "function" ? print : console.log;
const timers = [], listeners = {};
let at = 0;
globalThis.setTimeout = (fn) => { timers.push(fn); return timers.length; };
globalThis.clearTimeout = () => {};
globalThis.localStorage = { getItem: () => null, setItem() {} };
globalThis.location = { hash: "#/case/1" };
globalThis.addEventListener = (name, fn) => { listeners[name] = fn; };
globalThis.innerWidth = 400; globalThis.innerHeight = 800; globalThis.scrollY = 100;
globalThis.document = {
  title: "", visibilityState: "visible", addEventListener() {},
  body: { getBoundingClientRect: () => ({ right: 400 }) }, documentElement: { scrollHeight: 100000 },
  elementFromPoint: () => ({ closest: () => ({ dataset: { sec: "0", p: String(at) }, getBoundingClientRect: () => ({ top: 0 }) }) }),
};
const reader = await import("./reader.js");
const tick = async () => { for (let i = 0; i < 200; i++) await null; };
const text = (n) => (typeof n === "string" || typeof n === "number" ? String(n) : n.kids.map(text).join(""));
const all = (n, tag) => (n instanceof El ? [...(n.tag === tag ? [n] : []), ...n.kids.flatMap((k) => all(k, tag))] : []);
const open = async (cited_by) => {
  server.decision = { court: "대법원", case_no: "1", date: "2000-01-01", changed_by: [], mine: {}, cited_by,
    sections: [{ kind: "reason", head: "이 유", title: "", paras: Array.from({ length: 10 }, (_, i) => ({ text: `문단 ${i}` })) }] };
  const main = new El("main");
  await reader.caseView(main, "대법원", "1", "2000-01-01", () => true, false);
  return main;
};
const read = async (p) => { at = p; listeners.scroll(); timers.pop()(); await tick(); };

// (a) 끊긴 동안 다른 문단으로 갔다가 저장돼 있던 문단으로 돌아오면, 이어졌을 때 마지막 자리가 가야 한다
await open({ total: 0, hidden: 0, earlier: 0 });
reader.watchReading();
await read(3);
server.offline = true;
await read(6);
await read(3);
server.offline = false;
listeners.online();
await tick();
out(`reconnect ${log.join(",")}`);
await read(3);
await read(7);
out(`after ${log.join(",")}`);

// (c) 보내는 중(6, 곧 실패)에 7 로 옮기고 "이어졌다" 신호가 와도 7 이 저장돼야 한다
log.length = 0;
await read(3);
server.hold = true;
await read(6);
await read(7);
listeners.online();
await tick();
server.hold = false;
server.held.shift().broke(new Error("offline"));
await tick();
out(`race ${log.join(",")}`);

// (b) 보일 후속 판례가 없어도 뺀 것이 있으면 알린다
for (const [total, hidden, earlier] of [[0, 0, 2], [0, 1, 0], [0, 0, 0], [3, 0, 0]]) {
  const main = await open({ total, hidden, earlier });
  const box = all(main, "details").find((d) => text(d).includes("후속 판례"));
  if (!box) { out(`cited ${total}/${hidden}/${earlier} none`); continue; }
  box.open = true;
  box.on.toggle?.();
  await tick();
  const said = text(box);
  out(`cited ${total}/${hidden}/${earlier} radios=${all(box, "input").length} early=${said.includes("먼저 선고된 2건")} hidden=${said.includes("사본 1건")}`);
}
""",
}


@unittest.skipUnless(engine(), "JavaScript 실행기가 없다")
class Reader(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory(prefix="oyer-lex-") as tmp:
            for name, body in STUBS.items():
                (Path(tmp) / name).write_text(body, "utf-8")
            shutil.copy(ROOT / "web" / "reader.js", tmp)
            run = subprocess.run([*engine(), "main.js"], cwd=tmp, capture_output=True, encoding="utf-8", timeout=60)
        cls.lines, cls.report = run.stdout.splitlines(), f"rc={run.returncode}\n{run.stdout}\n{run.stderr}"

    def test_reconnect_sends_the_latest_place(self):
        self.assertIn("reconnect 3,3", self.lines, self.report)
        self.assertIn("after 3,3,7", self.lines, self.report)

    def test_retry_signal_during_a_failing_request_is_not_lost(self):
        self.assertIn("race 3,7", self.lines, self.report)

    def test_excluded_earlier_cases_are_announced(self):
        for want in ("cited 0/0/2 radios=0 early=true hidden=false", "cited 0/1/0 radios=0 early=false hidden=true",
                     "cited 0/0/0 none", "cited 3/0/0 radios=2 early=false hidden=false"):
            self.assertIn(want, self.lines, self.report)


if __name__ == "__main__":
    unittest.main()
