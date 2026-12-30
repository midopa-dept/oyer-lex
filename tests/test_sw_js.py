"""web/sw.js 를 가짜 Cache 와 가짜 서버에 붙여 실제로 돌린다. 실행기는 test_reader_js 와 같다."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from support import ROOT
from server import WRITE
from test_reader_js import engine

HARNESS = """
const out = typeof print === "function" ? print : console.log;
const ORIGIN = "http://127.0.0.1:8796";
class Headers {
  constructor(h) { this.m = new Map(h instanceof Headers ? h.m : Object.entries(h || {}).map(([k, v]) => [k.toLowerCase(), v])); }
  get(k) { return this.m.get(k.toLowerCase()) ?? null; }
  set(k, v) { this.m.set(k.toLowerCase(), String(v)); }
}
class Response {
  constructor(body, init = {}) { this.body = body; this.status = init.status ?? 200; this.headers = new Headers(init.headers); }
  get ok() { return this.status >= 200 && this.status < 300; }
  clone() { return new Response(this.body, { status: this.status, headers: this.headers }); }
  async blob() { return this.body; }
  async text() { return String(this.body); }
  async json() { return JSON.parse(this.body); }
}
class URL {
  constructor(u) { const m = /^([a-z]+:\\/\\/[^\\/]+)([^?#]*)\\??([^#]*)/.exec(u); this.origin = m[1]; this.pathname = m[2] || "/";
    const q = new Map(m[3].split("&").filter(Boolean).map((x) => x.split("=").map((y) => decodeURIComponent(y.replace(/\\+/g, " ")))));
    this.searchParams = { get: (k) => q.get(k) ?? null }; }
}
const key = (r) => (typeof r === "string" ? r : r.url);
class Cache {
  m = new Map();
  async match(r) { const x = this.m.get(key(r)); return x && x.clone(); }
  async put(r, res) { this.m.set(key(r), res.clone()); }
  async delete(r) { return this.m.delete(key(r)); }
  async keys() { return [...this.m.keys()].map((url) => ({ url })); }
}
const stores = new Map();
const caches = {
  async open(n) { if (!stores.has(n)) stores.set(n, new Cache()); return stores.get(n); },
  async delete(n) { return stores.delete(n); },
  async keys() { return [...stores.keys()]; },
  async match() {},
};
const server = { down: false, status: 200, epoch: "a", body: "" };
// 학습 기록이 든 서버. book 을 켜면 주소대로 답한다: 연속 통독 조각, 조문, 판례, 내 기록
const book = { on: false, note: "비밀 메모", held: null };
const law = "가 법", ref = `a:${law}:200`;
const mine = (r) => ({ note: r === ref ? book.note : null });
const reply = (req) => {
  const u = new URL(req.url), q = (k) => u.searchParams.get(k), path = decodeURIComponent(u.pathname);
  if (req.method && req.method !== "GET") { if (server.status === 200) book.note = null; return "{}"; }
  const name = /^\\/api\\/law\\/([^/]+)\\/stream$/.exec(path)?.[1];
  if (name) {
    const all = [100, 200, 300, 400, 500].filter((s) => s >= Number(q("from_sort") ?? 0) && s <= Number(q("to_sort") ?? 999999999));
    const n = Number(q("limit") ?? 20);
    return JSON.stringify({ items: (q("back") === "1" ? all.slice(-n) : all.slice(0, n)).map((sort) => ({ sort, mine: mine(`a:${name}:${sort}`) })) });
  }
  if (path === "/api/article") return JSON.stringify({ sort: Number(q("sort")), mine: mine(`a:${q("law")}:${q("sort")}`) });
  return JSON.stringify({ path, note: ["/api/mine", "/api/home"].includes(path) ? book.note : null });
};
const fetch = async (req) => {
  if (server.down) throw new Error("offline");
  if (book.on) {
    const body = reply(req);
    if (book.held && (req.method || "GET") === "GET") await new Promise((go) => book.held.push(go));
    return new Response(body, { status: server.status, headers: { "X-Data-Epoch": server.epoch } });
  }
  return new Response(server.body, { status: server.status, headers: { "X-Data-Epoch": server.epoch } });
};
const on = {};
const self = { addEventListener: (n, f) => { on[n] = f; }, clients: { claim: async () => {} }, skipWaiting: async () => {} };
new Function("self", "caches", "fetch", "location", "Response", "Headers", "URL", "setTimeout", SOURCE)(
  self, caches, fetch, { origin: ORIGIN }, Response, Headers, URL, () => 0);

async function go(path) {
  const waits = [];
  let answer;
  on.fetch({ request: { url: ORIGIN + path, method: "GET" }, respondWith: (p) => { answer = p; }, waitUntil: (p) => waits.push(p) });
  const res = await answer;
  await Promise.all(waits);
  return res;
}
const online = (status, epoch, body) => Object.assign(server, { down: false, status, epoch, body });
async function offline(label, path) {
  server.down = true;
  try {
    const res = await go(path);
    out(`${label}: ${res.status} ${res.body} cache=${res.headers.get("X-From-Cache")}`);
  } catch {
    out(`${label}: none`);
  }
}

const X = "/api/decision?no=x", Y = "/api/decision?no=y", Z = "/api/article?n=1";
online(200, "private", "secret-x"); await go(X);
online(200, "private", "secret-y"); await go(Y);
await offline("same generation", X);
// 공개판으로 바뀌었다: x 는 404, y 는 다시 묻지 않는다
online(404, "public", "gone"); await go(X);
await offline("withdrawn", X);
await offline("old generation", Y);
online(200, "public", "open-z"); await go(Z);
await offline("new generation", Z);
online(502, "public", "tunnel");
const bad = await go(Z);
out(`bad gateway: ${bad.body} cache=${bad.headers.get("X-From-Cache")}`);
online(404, "public", "gone"); await go(Z);
await offline("same generation 404", Z);
online(200, "public", "open-z"); await go(Z);
online(410, "public", "gone"); await go(Z);
await offline("same generation 410", Z);
// 옛 판 저장소는 새 서비스 워커가 켜질 때 지운다
await caches.open("oyer-lex-data-1");
const waits = [];
on.activate({ waitUntil: (p) => waits.push(p) });
await Promise.all(waits);
out(`stores ${(await caches.keys()).filter((k) => k.startsWith("oyer-lex-data-")).join(",")}`);

// 메모를 지우면 범위와 방향이 다른 조각까지 그 메모가 든 사본이 모두 사라진다
const S = `/api/law/${encodeURIComponent(law)}/stream?limit=`, A = (l, s) => `/api/article?law=${encodeURIComponent(l)}&sort=${s}`;
const holding = [`${S}20&from_sort=0&to_sort=999999999`, `${S}20&from_sort=200&to_sort=999999999`, `${S}2&from_sort=100&to_sort=300`, `${S}20&from_sort=0&to_sort=300&back=1`,
  `${S}2&from_sort=0&to_sort=299&back=1`, A(law, 200), "/api/mine", "/api/home"];
const others = [`${S}20&from_sort=300&to_sort=999999999`, `${S}2&from_sort=0&to_sort=999999999&back=1`, `/api/law/${encodeURIComponent("나 법")}/stream?limit=20&from_sort=0`,
  A(law, 100), A("나 법", 200), "/api/decision?court=c&no=1&date=d"];
const write = async (method, path, body, settle = true) => {
  const waits = [];
  let answer;
  const req = { url: ORIGIN + path, method, clone: () => ({ json: async () => JSON.parse(body) }) };
  on.fetch({ request: req, respondWith: (p) => { answer = p; }, waitUntil: (p) => waits.push(p) });
  if (!answer) return "passed";
  const res = await answer;
  if (settle) await Promise.all(waits);
  return res.status;
};
const prime = async () => { Object.assign(book, { on: true, note: "비밀 메모", held: null }); online(200, "private", ""); for (const p of [...holding, ...others]) await go(p); };
const saved = async (paths) => {
  const got = { kept: 0, leaked: 0 };
  server.down = true;
  for (const p of paths) try { const t = await (await go(p)).text(); got.kept++; if (t.includes("비밀")) got.leaked++; } catch { /* 사본이 없다 */ }
  server.down = false;
  return `${got.kept}/${paths.length} kept, ${got.leaked} leaked`;
};
await prime();
out(`before: ${await saved(holding)}; ${await saved(others)}`);
const body = JSON.stringify({ ref, body: "" });
await write("PUT", "/api/note", body);
out(`note deleted: ${await saved(holding)}; ${await saved(others)}`);

// 지운 직후 끊겨 새로 받지 못해도 옛 사본은 남지 않는다
await prime();
const real = caches.open;
{ const p = write("PUT", "/api/note", body); let cut = false; caches.open = async (n) => { if (!cut) { cut = true; server.down = true; } return real(n); }; await p; caches.open = real; }
out(`cut off after delete: ${await saved(holding)}; ${await saved(others)}`);

// 지우기 전에 물은 늦은 답은 사본이 되지 않는다
await prime();
book.held = [];
const late = go(holding[0]), lateOne = go(A(law, 200));
for (let i = 0; i < 50; i++) await null;
const slow = book.held;
book.held = null;
await write("PUT", "/api/note", body);
server.down = true;
for (const f of slow) f();
await Promise.all([late, lateOne]);
out(`late answers: ${slow.length} held, ${await saved(holding)}`);

await prime();
online(500, "private", "");
out(`refused write: ${await write("PUT", "/api/note", body)}, ${await saved(holding)}`);
await prime();
out(`reading place: ${await write("PUT", "/api/reading", body)}`);
for (const [method, path] of [["POST", "/api/highlight"], ["DELETE", "/api/highlight"], ["PUT", "/api/bookmark"], ["PUT", "/api/review-item"], ["POST", "/api/review/grade"], ["POST", "/api/review/undo"]]) {
  await prime();
  await write(method, path, JSON.stringify({ ref }));
  out(`${method} ${path}: ${await saved(holding)}`);
}
await prime();
await write("DELETE", "/api/highlight", '{"id":1}');
out(`unknown target: ${await saved(holding)}; ${await saved(others)}`);
"""


@unittest.skipUnless(engine(), "JavaScript 실행기가 없다")
class ServiceWorker(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = (ROOT / "web" / "sw.js").read_text("utf-8")
        with tempfile.TemporaryDirectory(prefix="oyer-lex-") as tmp:
            (Path(tmp) / "package.json").write_text('{"type": "module"}', "utf-8")
            (Path(tmp) / "main.js").write_text(f"const SOURCE = {json.dumps(source)};\n{HARNESS}", "utf-8")
            run = subprocess.run([*engine(), "main.js"], cwd=tmp, capture_output=True, encoding="utf-8", timeout=60)
        cls.lines, cls.report = run.stdout.splitlines(), f"rc={run.returncode}\n{run.stdout}\n{run.stderr}"

    def assert_lines(self, *wanted):
        for want in wanted:
            self.assertIn(want, self.lines, self.report)

    def test_saved_copy_is_served_only_within_one_generation(self):
        self.assert_lines("same generation: 200 secret-x cache=1", "new generation: 200 open-z cache=1",
                          "bad gateway: open-z cache=1")

    def test_private_text_never_returns_after_switching_to_public(self):
        self.assert_lines("withdrawn: none", "old generation: none")

    def test_definitive_not_found_evicts(self):
        self.assert_lines("same generation 404: none", "same generation 410: none")

    def test_old_data_cache_is_removed(self):
        self.assert_lines("stores oyer-lex-data-4")

    def test_deleted_note_is_gone_from_every_range_and_direction(self):
        self.assert_lines("before: 8/8 kept, 8 leaked; 6/6 kept, 0 leaked", "note deleted: 8/8 kept, 0 leaked; 6/6 kept, 0 leaked")

    def test_deleted_note_stays_gone_when_the_line_drops(self):
        self.assert_lines("cut off after delete: 0/8 kept, 0 leaked; 6/6 kept, 0 leaked")

    def test_answer_asked_before_the_delete_is_not_saved(self):
        self.assert_lines("late answers: 2 held, 8/8 kept, 0 leaked")

    def test_refused_write_and_reading_place_keep_the_copies(self):
        self.assert_lines("refused write: 500, 8/8 kept, 8 leaked", "reading place: passed")

    def test_every_study_write_renews_the_copies(self):
        for name in ("POST /api/highlight", "DELETE /api/highlight", "PUT /api/bookmark", "PUT /api/review-item", "POST /api/review/grade", "POST /api/review/undo"):
            self.assert_lines(f"{name}: 8/8 kept, 0 leaked")
        self.assert_lines("unknown target: 8/8 kept, 0 leaked; 6/6 kept, 0 leaked")

    def test_the_list_of_study_writes_matches_the_server(self):
        """기록을 고치는 길이 서버에 새로 생기면 서비스 워커도 알아야 한다. 읽던 자리와 본 기록은 사본의 메모와 상관없다."""
        source = (ROOT / "web" / "sw.js").read_text("utf-8")
        routes = {path for _, path in WRITE}
        self.assertGreater(len(routes), 7)
        for path in routes - {"/api/history", "/api/reading"}:
            self.assertIn(f'"{path}"', source)


if __name__ == "__main__":
    unittest.main()
