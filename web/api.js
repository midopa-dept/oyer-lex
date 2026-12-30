import { $ } from "./dom.js";

export class ApiError extends Error {
  constructor(message, status, data) { super(message); this.status = status; this.data = data || {}; }
}

function offline(on) {
  const el = $("offline");
  el.hidden = !on;
  if (on) el.textContent = "연결이 없어 이 기기에 남은 사본을 보여 줍니다. 메모와 복습은 저장되지 않습니다.";
}

async function call(path, init) {
  let res;
  try {
    res = await fetch(path, { credentials: "same-origin", ...init });
  } catch (e) {
    if (e.name === "AbortError") throw e;
    throw new ApiError("서버에 닿지 않습니다. 연결을 확인하고 다시 해 보세요.", 0);
  }
  let data = {};
  try { data = await res.json(); } catch { /* 아래에서 상태로 알린다 */ }
  if (!res.ok) throw new ApiError(data.error || `읽지 못했습니다(${res.status}).`, res.status, data);
  offline(res.headers.get("X-From-Cache") === "1");
  return data;
}

export function get(path, params, signal) {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params || {})) if (v !== null && v !== undefined && v !== "") q.set(k, v);
  const s = q.toString();
  return call(s ? `${path}?${s}` : path, { signal });
}

export function send(method, path, body) {
  return call(path, {
    method,
    headers: { "Content-Type": "application/json", "X-Requested-With": "oyer-lex" },
    body: JSON.stringify(body),
  });
}
