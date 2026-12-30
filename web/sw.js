"use strict";
// 앱 껍데기는 판마다 통째로 받아 두고, 본 적 있는 조문과 판례는 사본을 남긴다.
// 검색과 내보내기는 손대지 않는다. 메모·표시·북마크·복습을 고치면 그것이 든 사본을 버리고 새로 받는다.
// 사본에는 그 자료의 판(X-Data-Epoch)이 붙는다. 서버의 자료나 공개 범위가 바뀌면 옛 판의 사본은 버리고 다시는 내지 않는다.
const SHELL = "oyer-lex-shell-__VERSION__";
const DATA = "oyer-lex-data-4";
const EPOCH = "oyer-lex-epoch";
const EPOCH_KEY = "/__epoch";
const FILES = ["/", "/app.css", "/theme.js", "/app.js", "/dom.js", "/api.js", "/statute.js", "/toc.js", "/read.js", "/cases.js", "/reader.js", "/mine.js",
  "/manifest.webmanifest", "/icon.svg", "/icon-192.png"];
const KEEP = ["/api/home", "/api/article", "/api/peek", "/api/law", "/api/linked", "/api/brief", "/api/decision", "/api/cited-by", "/api/recent-cases", "/api/mine", "/api/laws", "/api/backrefs", "/api/article/history"];
const STREAM = /^\/api\/law\/[^/]+\/stream$/;
const STUDY = ["/api/note", "/api/highlight", "/api/bookmark", "/api/review-item", "/api/review-item/resume", "/api/review/grade", "/api/review/undo"];
const LIMIT = 400;
const PATIENCE = 4000;

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(SHELL).then((c) => c.addAll(FILES.map((f) => new Request(f, { cache: "reload" })))).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil((async () => {
    for (const k of await caches.keys()) {
      if ((k.startsWith("oyer-lex-shell-") && k !== SHELL) || (k.startsWith("oyer-lex-data-") && k !== DATA)) await caches.delete(k);
    }
    await self.clients.claim();
  })());
});

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (url.origin !== location.origin) return;
  if (e.request.method !== "GET") {
    if (STUDY.includes(url.pathname)) e.respondWith(write(e));
    return;
  }
  if (KEEP.includes(url.pathname) || STREAM.test(url.pathname)) e.respondWith(fresh(e));
  else if (FILES.includes(url.pathname)) e.respondWith(shell(e.request, url.pathname));
});

async function shell(request, path) {
  const hit = await caches.match(path, { cacheName: SHELL });
  return hit || fetch(request);
}

async function epoch() {
  const hit = await (await caches.open(EPOCH)).match(EPOCH_KEY);
  return hit ? hit.text() : "";
}

/** 사본 창고를 고치는 일은 한 줄로 세운다. 겹쳐 온 답끼리 방금 받은 사본을 지우거나 버린 것을 되살리지 않는다. */
let line = Promise.resolve();
function inLine(job) {
  line = line.catch(() => {}).then(job);
  return line;
}

/** 서버가 알려 준 판이 바뀌었으면 받아 둔 사본을 모두 버린다. */
const note = (res) => inLine(() => adopt(res));

// 내 기록을 고칠 때마다 오른다. 그 전에 물은 답에는 옛 기록이 들었을 수 있어 사본으로 남기지 않는다
let writes = 0;
const personal = (path) => STREAM.test(path) || ["/api/article", "/api/decision", "/api/mine", "/api/home"].includes(path);

async function write(e) {
  const ref = await e.request.clone().json().then((b) => (typeof b.ref === "string" ? b.ref : ""), () => "");
  writes++;
  const res = await fetch(e.request);
  writes++;
  if (res.ok) {
    try {
      const stale = await inLine(() => forget(ref));
      e.waitUntil(Promise.all(stale.map(renew)));
    } catch { /* 저장 공간 문제로 끝난 쓰기를 실패로 알리지 않는다 */ }
  }
  return res;
}

/** ref 의 기록이 든 사본을 범위와 방향을 가리지 않고 모두 버린다. 무엇인지 모르면 기록이 든 것을 다 버린다. */
async function forget(ref) {
  const cache = await caches.open(DATA);
  const gone = [];
  for (const k of await cache.keys()) if (await holds(cache, k, ref)) { await cache.delete(k); gone.push(k); }
  return gone;
}

async function holds(cache, request, ref) {
  const url = new URL(request.url), path = url.pathname, q = url.searchParams;
  if (!personal(path)) return false;
  if (!ref || path === "/api/mine" || path === "/api/home") return true;
  if (path === "/api/article") return ref === `a:${q.get("law")}:${q.get("sort")}`;
  if (path === "/api/decision") return ref === `p:${q.get("court")}:${q.get("no")}:${q.get("date")}`;
  const law = decodeURIComponent(path.split("/")[3]);
  if (!ref.startsWith(`a:${law}:`)) return false;
  try {
    return (await (await cache.match(request)).json()).items.some((a) => ref === `a:${law}:${a.sort}`);
  } catch { return true; }
}

/** 버린 사본을 새 기록으로 다시 받는다. 끊겼으면 없는 채로 둔다. */
async function renew(request) {
  const at = writes;
  try {
    const res = await fetch(request);
    if (!res.ok) return;
    await note(res);
    await keep(request, res, at);
  } catch { /* 다음에 볼 때 받는다 */ }
}

async function adopt(res) {
  const now = res.headers.get("X-Data-Epoch");
  if (!now || now === (await epoch())) return;
  await caches.delete(DATA);
  await (await caches.open(EPOCH)).put(EPOCH_KEY, new Response(now));
}

async function fresh(e) {
  const at = writes;
  const live = fetch(e.request).then(async (res) => {
    const copy = res.ok ? res.clone() : null;
    try {
      await note(res);
      // 없어졌거나 공개 범위에서 빠진 것은 사본도 지운다
      if (res.status === 404 || res.status === 410) await (await caches.open(DATA)).delete(e.request);
    } catch { /* 저장 공간 문제로 살아 있는 답을 버리지 않는다 */ }
    if (copy) e.waitUntil(keep(e.request, copy, at));
    return res;
  });
  live.catch(() => {});
  const saved = async () => {
    const hit = await (await caches.open(DATA)).match(e.request);
    return hit && (hit.headers.get("X-Data-Epoch") || "") === (await epoch()) ? stamp(hit) : undefined;
  };
  const slow = new Promise((done) => setTimeout(done, PATIENCE, null));
  try {
    const res = await Promise.race([live, slow]);
    // 터널만 살아 있고 서버가 꺼졌을 때의 502 도 연결 없음으로 본다
    if (res && ![502, 503, 504].includes(res.status)) return res;
    return (await saved()) || (res ?? await live);
  } catch (err) {
    const old = await saved();
    if (old) return old;
    throw err;
  }
}

async function stamp(res) {
  const headers = new Headers(res.headers);
  headers.set("X-From-Cache", "1");
  return new Response(await res.blob(), { status: res.status, headers });
}

function keep(request, res, at) {
  return inLine(async () => {
    if (at !== writes && personal(new URL(request.url).pathname)) return;
    await store(request, res);
  });
}

async function store(request, res) {
  const cache = await caches.open(DATA);
  await cache.delete(request);
  await cache.put(request, res);
  const keys = await cache.keys();
  for (const k of keys.slice(0, Math.max(0, keys.length - LIMIT))) await cache.delete(k);
}
