#!/usr/bin/env python3
"""oyer-lex 서버. 내 기기에서 도는 법전이다. 표준 라이브러리만 쓰고 127.0.0.1 에만 연다.

밖에서 볼 때는 `tailscale serve` 같은 사설망 앞단을 세운다(deploy/README_DEPLOY.md). 이 서버에는 로그인이 없다.
"""
from __future__ import annotations

import argparse
import contextlib
import gzip
import hashlib
import ipaddress
import json
import os
import re
import signal
import socketserver
import sqlite3
import sys
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

import build_index
import config
import download
from export_md import export_markdown
from legal_db import CHIPS, IndexMissing, IndexRefused, IndexSwapped, LegalDB, index_mark, mark_of
from legal_text import article_name, cut_utf16
from ox_cards import OxCards
from study_db import Conflict, StudyDB, StudyError, parse_ref, reanchor

MAX_BODY = 128 * 1024
STREAM_MAX = 60             # 이어 읽기에서 한 번에 내주는 조문 수의 상한
LAST_SORT = 999_999_999
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/theme.js": ("theme.js", "text/javascript; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/dom.js": ("dom.js", "text/javascript; charset=utf-8"),
    "/api.js": ("api.js", "text/javascript; charset=utf-8"),
    "/read.js": ("read.js", "text/javascript; charset=utf-8"),
    "/toc.js": ("toc.js", "text/javascript; charset=utf-8"),
    "/statute.js": ("statute.js", "text/javascript; charset=utf-8"),
    "/cases.js": ("cases.js", "text/javascript; charset=utf-8"),
    "/reader.js": ("reader.js", "text/javascript; charset=utf-8"),
    "/mine.js": ("mine.js", "text/javascript; charset=utf-8"),
    "/sw.js": ("sw.js", "text/javascript; charset=utf-8"),
    "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json; charset=utf-8"),
    "/icon.svg": ("icon.svg", "image/svg+xml"),
    "/icon-maskable.svg": ("icon-maskable.svg", "image/svg+xml"),
    "/icon-180.png": ("icon-180.png", "image/png"),
    "/icon-192.png": ("icon-192.png", "image/png"),
    "/icon-512.png": ("icon-512.png", "image/png"),
}
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; "
        "manifest-src 'self'; worker-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'; "
        "require-trusted-types-for 'script'; trusted-types oyer-lex-sw"),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
}


class ApiError(Exception):
    def __init__(self, status: int, message: str, **extra):
        super().__init__(message)
        self.status, self.payload = status, {"error": message, **extra}


def verify_index(path: Path) -> tuple | None:
    """공개한 색인의 자리면 박아 둔 SHA-256 과 견주고, 확인한 그 파일의 mark 를 준다. 다르면 IndexRefused.

    그 자리에 파일이 없으면 어떤 파일과도 같지 않은 () 이고, 사용자가 정한 자리면 견주지 않고 None 이다.
    """
    if not config.same_path(path, config.release_index()):
        return None
    if not path.exists():
        return ()
    st = download.checked(download.INDEX, path)
    if st is None:
        raise IndexRefused(f"{path.name} 이 공개한 색인과 달라 열지 않습니다. 파일은 그대로 두었습니다. 다른 곳으로 옮긴 뒤 다시 켜세요. / "
                           f"{path.name} differs from the published index and was not opened.")
    return mark_of(st)


def open_legal(index: Path | None = None, archive: Path | None = None, **k) -> LegalDB:
    """색인을 여는 하나뿐인 길. 켤 때와 켜진 채로 다시 열 때가 같다. 확인한 파일이 그대로 있어야 연다."""
    path = Path(index or config.INDEX_DB)
    return LegalDB(path, archive, only=verify_index(path), **k)


class App:
    """요청 처리에 필요한 것 묶음. 시험에서는 경로를 바꿔 만든다."""

    def __init__(self, legal: LegalDB, study: StudyDB, ox: OxCards, web: Path = config.WEB_DIR):
        self.legal, self.study, self.ox, self.web = legal, study, ox, web
        self._previous: LegalDB | None = None
        self._bad_mark: tuple | None = None
        self._reload_lock = threading.Lock()
        h = hashlib.sha256()
        for name, _ in sorted(STATIC.values()):
            h.update(name.encode() + b"\0" + (web / name).read_bytes())
        self.version = h.hexdigest()[:12]

    def close(self) -> None:
        self.legal.close()
        if self._previous:
            self._previous.close()
        self.study.close()

    def reload_if_swapped(self) -> None:
        """tools/refresh_db.py 가 색인을 새것으로 바꾸면 다음 요청부터 새것을 읽는다.

        공개한 색인의 자리에서는 새 파일도 공개한 것과 같아야 한다. 다르면 전에 확인하고 열어 둔 파일을 계속 읽는다.
        열어 둔 그 파일이 고쳐졌으면 503 이다. 그 자리가 비거나 다른 파일이 와도 그대로이고, 확인한 색인을 새로 열어야만 풀린다.
        """
        with self._reload_lock:
            self._reopen_if_swapped()
            if not self._intact():
                raise ApiError(503, "켜져 있는 동안 색인 파일의 내용이 바뀌어 더 읽지 않습니다. 공개한 색인을 다시 받아 켜 주세요.")

    def _reopen_if_swapped(self) -> None:
        now = self.legal
        try:
            mark = index_mark(now.index_path)
        except OSError:
            return
        if mark in (now.index_mark, self._bad_mark):
            return
        try:
            fresh = open_legal(now.index_path, now.archive_path, today=now.today)
        except (IndexMissing, IndexSwapped, sqlite3.Error, KeyError, OSError) as e:
            self._bad_mark = mark
            print(f"새 색인을 쓰지 않습니다: {e if isinstance(e, IndexRefused) else type(e).__name__}", file=sys.stderr, flush=True)
            return
        if self._previous:
            self._previous.close()
        self._previous, self.legal = now, fresh

    def _intact(self) -> bool:
        """공개한 것으로 확인하고 연 바로 그 파일이 그대로인지. 한 번 아니면 그 연결은 다시 쓰지 않는다.

        이름을 옮기거나 지우기만 해도 파일의 신원이 달라지므로, 달라졌으면 붙든 파일을 한 번 다시 읽어 견준다.
        """
        db = self.legal
        if db.held is None:                         # 사용자가 정한 자리의 색인
            return True
        if not db.tainted and mark_of(os.fstat(db.held.fileno())) != db.held_mark:
            st = download.unchanged(download.INDEX, db.held)
            if st is None:
                db.tainted = True
                print("열어 둔 색인의 내용이 바뀌어 더 읽지 않습니다.", file=sys.stderr, flush=True)
            else:
                db.held_mark = mark_of(st)
        return not db.tainted

    # ── 읽기 ────────────────────────────────────────────────
    def home(self, p) -> dict:
        q = self.study.queue(opens=self._opens)
        return {"chips": [{"short": s, "law": n} for s, n in CHIPS if n in self.legal.laws],
                "recent": self._label(self.study.history("article", 12)), "due": q["due"], "status": self.legal.status(),
                "meta": self.legal.freshness(), "kinds": self.legal.law_kinds(), "source_url": config.SOURCE_URL, "version": config.VERSION}

    def search(self, p) -> dict:
        scope = p.get("scope", "all")
        if scope not in ("all", "statute", "case"):
            raise ApiError(400, "검색 범위 값이 틀립니다.")
        return self.legal.search(p.get("q", ""), p.get("law"), scope)

    def decisions(self, p) -> dict:
        items, nxt, how = self.legal.find_decisions(p.get("q", ""), p.get("cursor"), 20, p.get("en_banc") == "1")
        return {"decisions": items, "next": nxt, **({"relaxed": how} if how else {})}

    def recent_cases(self, p) -> dict:
        return {"recent": self._label(self.study.history("decision", 30))}

    def article(self, p) -> dict:
        law, sort = self._law_sort(p)
        a = self.legal.article(law, sort)
        if a is None:
            raise ApiError(404, "그 조문이 색인에 없습니다.")
        mine = self.study.mine(f"a:{law}:{sort}")
        mine["highlights"] = reanchor(mine["highlights"], a["paras"])
        return {**a, "mine": mine, "ox": self.ox.for_article(law, sort)}

    def peek(self, p) -> dict:
        law, sort = self._law_sort(p)
        to = _int(p.get("to", str(sort)), "to")
        r = self.legal.article_range(law, sort, max(sort, to))
        if r is None:
            raise ApiError(404, "그 조문이 색인에 없습니다.")
        return r

    def law(self, p) -> dict:
        r = self.legal.law_toc(p.get("name", ""))
        if r is None:
            raise ApiError(404, "그 법이 색인에 없습니다.")
        return r

    def laws(self, p) -> dict:
        return {**self.legal.law_list(p.get("q", "")[:100], p.get("kind", "")[:40]), "meta": self.legal.freshness()}

    def stream(self, p) -> dict:
        """조문을 이어서 읽을 때 쓰는 조각. 내 표시와 메모도 함께 준다."""
        start, end = _int(p.get("from_sort", "0"), "from_sort"), _int(p.get("to_sort", str(LAST_SORT)), "to_sort")
        limit = _int(p.get("limit", "20"), "limit")
        if start < 0 or end < 0 or not 1 <= limit <= STREAM_MAX or p.get("back", "0") not in ("0", "1"):
            raise ApiError(400, f"범위가 틀립니다. limit 은 1–{STREAM_MAX} 사이여야 합니다.")
        r = self.legal.stream(p.get("name", "")[:200], start, end, limit, p.get("back") == "1")
        if r is None:
            raise ApiError(404, "그 법이 색인에 없습니다.")
        for a in r["items"]:
            a["mine"] = self.study.mine(f"a:{a['law']}:{a['sort']}")
            a["mine"]["highlights"] = reanchor(a["mine"]["highlights"], a["paras"])
        return r

    def backrefs(self, p) -> dict:
        r = self.legal.backrefs(*self._law_sort(p), p.get("cursor"))
        if r is None:
            raise ApiError(404, "그 법이 색인에 없습니다.")
        return r

    def article_history(self, p) -> dict:
        r = self.legal.history(*self._law_sort(p), p.get("old"))
        if r is None:
            raise ApiError(404, "그 조문이 색인에 없습니다.")
        return r

    def linked(self, p) -> dict:
        law, sort = self._law_sort(p)
        r = self.legal.linked(law, sort, p.get("cursor"))
        if r is None:
            raise ApiError(404, "그 법이 색인에 없습니다.")
        return r

    def brief(self, p) -> dict:
        sort = _int(p["sort"], "sort") if "sort" in p else None
        r = self.legal.decision_brief(*self._case(p), p.get("law"), sort)
        if r is None:
            raise ApiError(404, "원본 DB에서 그 판례를 찾지 못했습니다.")
        return r

    def decision(self, p) -> dict:
        court, no, date = self._case(p)
        d = self.legal.decision(court, no, date)
        if d is None:
            raise ApiError(404, "그 판례가 색인에 없습니다.")
        ref = f"p:{court}:{no}:{date}"
        ox = [] if d.get("missing_body") else self.ox.for_decision(court, no, date)
        return {**d, "mine": {**self.study.mine(ref), "reading": self.study.reading(ref)}, "ox": ox}

    def cited_by(self, p) -> dict:
        order, start = p.get("order", "weight"), _int(p.get("start", "0"), "start")
        if order not in ("weight", "new") or start < 0:
            raise ApiError(400, "목록 순서나 시작 값이 틀립니다.")
        r = self.legal.cited_by(*self._case(p), order, start)
        if r is None:
            raise ApiError(404, "그 판례가 색인에 없습니다.")
        return r

    def mine(self, p) -> dict:
        d = self.study.lists()
        return {k: self._label(v) for k, v in d.items()}

    def review(self, p) -> dict:
        q = self.study.queue(p.get("extra") == "1", self._opens, set(p.get("skip", "").split("\n")))
        return {**q, **{k: self._label(q[k]) for k in ("items", "paused", "gone")}}

    def _opens(self, ref: str) -> bool:
        """이 조문이나 판례를 지금 자료로 열 수 있는가."""
        r = parse_ref(ref)
        found = self.legal.label(r["law"], r["sort"]) if r["type"] == "article" else self.legal.find_decision(r["court"], r["case_no"], r["date"])
        return found is not None

    def _label(self, rows: list[dict]) -> list[dict]:
        out = []
        for r in rows:
            ref = parse_ref(r["ref"])
            if ref["type"] == "article":
                lab = self.legal.label(ref["law"], ref["sort"])
                ref["article"] = article_name(*divmod(ref["sort"], 100))
                ref["title"] = lab["title"] if lab else None
                ref["gone"], ref["not_yet"] = lab is None, lab and lab["not_yet"]
            else:
                row = self.legal.find_decision(ref["court"], ref["case_no"], ref["date"])
                ref["name"] = row["case_name"] if row else None
                ref["gone"] = row is None
            out.append({**r, "target": ref})
        return out

    @staticmethod
    def _law_sort(p) -> tuple[str, int]:
        return p.get("law", "")[:200], _int(p.get("sort"), "sort")

    @staticmethod
    def _case(p) -> tuple[str, str, str]:
        return p.get("court", ""), p.get("no", "")[:200], p.get("date", "")

    # ── 쓰기 ────────────────────────────────────────────────
    def _target_exists(self, ref: str) -> dict:
        t = parse_ref(ref)
        ok = (self.legal.article(t["law"], t["sort"], brief=True) if t["type"] == "article"
              else self.legal.find_decision(t["court"], t["case_no"], t["date"]))
        if not ok:
            raise ApiError(404, "가리키는 조문이나 판례가 색인에 없습니다.")
        return ok if t["type"] == "article" else {}

    def add_highlight(self, b) -> dict:
        art = self._target_exists(_str(b, "ref"))
        para, s, e = (_int(b.get(k), k) for k in ("para", "s", "e"))
        paras = art.get("paras") or []
        if not (0 <= para < len(paras)) or cut_utf16(paras[para]["text"], s, e) != b.get("quote"):
            raise ApiError(409, "화면의 조문이 지금 색인과 다릅니다. 새로 고친 뒤 다시 표시하세요.")
        return self.study.add_highlight(b["ref"], para, s, e, _str(b, "kind"), b["quote"], b.get("whole") is True)

    def put_note(self, b) -> dict:
        self._target_exists(_str(b, "ref"))
        base = b.get("base")
        if base is not None and not isinstance(base, str):
            raise ApiError(400, "base 값이 틀립니다.")
        return {"note": self.study.put_note(b["ref"], _str(b, "body"), base)}

    def put_bookmark(self, b) -> dict:
        ref, on = _str(b, "ref"), b.get("on") is True
        if on:
            self._target_exists(ref)
        self.study.set_bookmark(ref, on)
        return {"bookmarked": on}

    def post_history(self, b) -> dict:
        self._target_exists(_str(b, "ref"))
        self.study.touch(b["ref"])
        return {"ok": True}

    def put_review(self, b) -> dict:
        self._target_exists(_str(b, "ref"))
        cue = b.get("cue")
        return {"review": self.study.add_review(b["ref"], b.get("reason", "주의"), cue)}

    def put_reading(self, b) -> dict:
        self._target_exists(_str(b, "ref"))
        self.study.put_reading(b["ref"], _int(b.get("sec"), "sec"), _int(b.get("para"), "para"), _str(b, "quote"))
        return {"ok": True}

    def delete_reading(self, b) -> dict:
        return {"removed": self.study.clear_reading(_str(b, "ref"))}

    def grade(self, b) -> dict:
        return self.study.grade(_str(b, "ref"), _str(b, "grade"))

    def undo(self, b) -> dict:
        if not self.study.undo(_int(b.get("log_id"), "log_id")):
            raise ApiError(409, "되돌릴 수 있는 판정이 아닙니다.")
        return {"ok": True}

    def resume(self, b) -> dict:
        if not self.study.resume_review(_str(b, "ref")):
            raise ApiError(404, "멈춘 항목이 아닙니다.")
        return {"ok": True}

    def delete_review(self, b) -> dict:
        return {"removed": self.study.remove_review(_str(b, "ref"))}

    def delete_highlight(self, b) -> dict:
        if not self.study.delete_highlight(_int(b.get("id"), "id")):
            raise ApiError(404, "그 표시가 없습니다.")
        return {"ok": True}


GET = {"/api/home": App.home, "/api/search": App.search, "/api/decisions": App.decisions, "/api/article": App.article,
       "/api/peek": App.peek, "/api/law": App.law, "/api/laws": App.laws, "/api/backrefs": App.backrefs,
       "/api/article/history": App.article_history, "/api/linked": App.linked, "/api/brief": App.brief,
       "/api/decision": App.decision, "/api/cited-by": App.cited_by,
       "/api/mine": App.mine, "/api/review": App.review, "/api/recent-cases": App.recent_cases}
WRITE = {("POST", "/api/highlight"): App.add_highlight, ("DELETE", "/api/highlight"): App.delete_highlight,
         ("PUT", "/api/note"): App.put_note, ("PUT", "/api/bookmark"): App.put_bookmark,
         ("POST", "/api/history"): App.post_history, ("PUT", "/api/review-item"): App.put_review,
         ("DELETE", "/api/review-item"): App.delete_review, ("POST", "/api/review-item/resume"): App.resume,
         ("PUT", "/api/reading"): App.put_reading, ("DELETE", "/api/reading"): App.delete_reading,
         ("POST", "/api/review/grade"): App.grade, ("POST", "/api/review/undo"): App.undo}


_STREAM = re.compile(r"/api/law/([^/]{1,900})/stream")


def _int(v, name: str) -> int:
    if isinstance(v, bool) or not re.fullmatch(r"-?\d{1,9}", str(v if v is not None else "")):
        raise ApiError(400, f"{name} 값이 틀립니다.")
    return int(v)


def _str(b: dict, name: str) -> str:
    v = b.get(name)
    if not isinstance(v, str):
        raise ApiError(400, f"{name} 값이 틀립니다.")
    return v


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "oyer-lex"
    sys_version = ""
    timeout = 30
    server: "LawServer"

    def do_GET(self) -> None:
        self._run(self._get)

    do_HEAD = do_GET

    def do_POST(self) -> None:
        self._run(self._write)

    do_PUT = do_DELETE = do_POST

    # ── 공통 ────────────────────────────────────────────────
    def _run(self, fn) -> None:
        self._epoch = None                          # 같은 연결의 앞 요청 값을 물려받지 않는다
        try:
            self._check_host()
            self.server.app.reload_if_swapped()
            self._epoch = self.server.app.legal.epoch()
            fn()
        except IndexSwapped:
            self._json({"error": "자료가 방금 새로 바뀌었습니다. 다시 시도해 주세요."}, 503, close=True)
        except ApiError as e:
            self._json(e.payload, e.status, close=True)
        except Conflict as e:
            self._json({"error": str(e), "current": e.current}, 409, close=True)
        except StudyError as e:
            self._json({"error": str(e)}, 400, close=True)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            self.close_connection = True
        except Exception as e:                      # 내부 사정은 기록에만 남긴다
            self.log_error("%s %s: %r", self.command, urlsplit(self.path).path, e)
            self._json({"error": "서버에서 오류가 났습니다. 서버 기록을 확인하세요."}, 500, close=True)

    def _check_host(self) -> None:
        """다른 이름으로 이 서버를 부르는 것(DNS rebinding)을 막는다."""
        host = (self.headers.get("Host") or "").lower()
        if len(self.headers.get_all("Host") or []) != 1 or host not in self.server.allowed_hosts:
            raise ApiError(421, "허용하지 않은 주소 이름입니다. 서버를 --allow-host 로 띄웠는지 확인하세요.")

    def _check_same_origin(self) -> None:
        if self.headers.get("X-Requested-With") != "oyer-lex":
            raise ApiError(403, "X-Requested-With 헤더가 없습니다.")
        origin = self.headers.get("Origin")
        if origin is not None:
            o = urlsplit(origin)
            if o.scheme not in ("http", "https") or o.netloc.lower() != self.headers["Host"].lower():
                raise ApiError(403, "다른 출처에서 온 요청입니다.")
        if self.headers.get("Sec-Fetch-Site") not in (None, "same-origin"):
            raise ApiError(403, "다른 출처에서 온 요청입니다.")
        if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
            raise ApiError(415, "application/json 만 받습니다.")

    def _get(self) -> None:
        u = urlsplit(self.path)
        app = self.server.app
        if u.path in STATIC:
            return self._static(u.path)
        if u.path == "/api/export.md":
            name = f"oyer-lex-notes-{config.today_kst()}.md"
            return self._send(200, export_markdown(app.legal, app.study).encode(), "text/markdown; charset=utf-8",
                              {"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})
        fn = GET.get(u.path)
        by_name = _STREAM.fullmatch(u.path)
        if by_name:
            fn = App.stream
        if fn is None:
            raise ApiError(404, "없는 주소입니다.")
        try:
            params = {k: v[-1] for k, v in parse_qs(u.query, max_num_fields=12, errors="strict").items()}
        except (ValueError, UnicodeDecodeError):
            raise ApiError(400, "주소의 값이 틀립니다.") from None
        if by_name:
            params["name"] = unquote(by_name[1])
        self._json(fn(app, params))

    def _write(self) -> None:
        self._check_same_origin()
        fn = WRITE.get((self.command, urlsplit(self.path).path))
        if fn is None:
            raise ApiError(404, "없는 주소입니다.")
        n = self.headers.get("Content-Length") or ""
        if self.headers.get("Transfer-Encoding") or len(self.headers.get_all("Content-Length") or []) != 1 or not re.fullmatch(r"[0-9]{1,9}", n):
            raise ApiError(411, "Content-Length 가 있어야 합니다.")
        if int(n) > MAX_BODY:
            raise ApiError(413, "내용이 너무 큽니다.")
        try:
            body = json.loads(self.rfile.read(int(n)))
        except (ValueError, UnicodeDecodeError):
            raise ApiError(400, "JSON 이 아닙니다.") from None
        if not isinstance(body, dict):
            raise ApiError(400, "JSON 객체가 아닙니다.")
        self._json(fn(self.server.app, body))

    def _static(self, path: str) -> None:
        name, ctype = STATIC[path]
        data = (self.server.app.web / name).read_bytes()
        if name == "sw.js":
            data = data.replace(b"__VERSION__", self.server.app.version.encode())
        self._send(200, data, ctype, {"Cache-Control": "no-cache"}, etag=True)

    def _json(self, obj: dict, status: int = 200, close: bool = False) -> None:
        headers = {"Cache-Control": "no-store"}
        if self._epoch:
            headers["X-Data-Epoch"] = self._epoch
        self._send(status, json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode(),
                   "application/json; charset=utf-8", headers, close=close)

    def _send(self, status: int, data: bytes, ctype: str, headers: dict, etag: bool = False, close: bool = False) -> None:
        tag = f'"{hashlib.sha256(data).hexdigest()[:20]}"' if etag else None
        if tag and self.headers.get("If-None-Match") == tag:
            status, data = 304, b""
        packed = len(data) > 1200 and not ctype.startswith("image/png") and "gzip" in (self.headers.get("Accept-Encoding") or "")
        if packed:
            data = gzip.compress(data, 5 if len(data) < 200_000 else 2)      # 큰 결정은 조금 덜 줄이고 빨리 보낸다
        self.send_response(status, HTTPStatus(status).phrase)
        self.send_header("Content-Type", ctype)
        if status != 304:
            self.send_header("Content-Length", str(len(data)))
        for k, v in {**SECURITY_HEADERS, **headers}.items():
            self.send_header(k, v)
        self.send_header("Vary", "Accept-Encoding")
        if packed:
            self.send_header("Content-Encoding", "gzip")
        if tag:
            self.send_header("ETag", tag)
        if close:
            self.close_connection = True
            self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def log_error(self, fmt: str, *args) -> None:
        if not fmt.startswith("Request timed out"):       # 놀고 있던 연결이 닫힌 것은 오류가 아니다
            super().log_error(fmt, *args)

    def log_request(self, code="-", size="-") -> None:
        """무엇을 찾았는지는 남기지 않는다. 경로만 적는다."""
        if self.server.verbose:
            sys.stderr.write(f"{self.log_date_time_string()} {self.command} {urlsplit(self.path).path} {int(code)}\n")


class LawServer(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 32
    allow_reuse_address = os.name != "nt"          # Windows 에서는 켜면 두 서버가 같은 포트를 나눠 잡는다

    def server_bind(self) -> None:
        """HTTPServer 는 여기서 127.0.0.1 의 이름을 DNS 에 되묻는다. 쓰지 않는 이름인데, 답이 늦은 기기에서는 켜는 데 30초가 넘게 걸린다."""
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def __init__(self, app: App, host: str = "127.0.0.1", port: int = 8796, allow_hosts=(), verbose: bool = False):
        if not ipaddress.ip_address(host).is_loopback:
            raise ValueError("127.0.0.1 같은 루프백 주소에만 연다")
        super().__init__((host, port), Handler)
        self.app, self.verbose = app, verbose
        real = self.server_address[1]
        self.allowed_hosts = {f"127.0.0.1:{real}", f"localhost:{real}"} | {h.lower() for h in allow_hosts}


def main() -> int:
    ap = argparse.ArgumentParser(description="oyer-lex: 내 기기에서 도는 법전(127.0.0.1 전용)", allow_abbrev=False)
    ap.add_argument("--port", type=int, default=8796)
    ap.add_argument("--allow-host", action="append", default=[], metavar="이름",
                    help="앞단(tailscale serve 등)으로 부를 때의 이름. 예) <your-host>.ts.net:8456")
    ap.add_argument("--cards", type=Path, default=None, help="O/X 카드 JSONL. 없으면 OYER_LEX_CARDS 나 data/cards.jsonl")
    ap.add_argument("--verbose", action="store_true", help="요청 경로를 기록한다(검색어는 적지 않는다)")
    ap.add_argument("--max-seconds", type=int, default=0, help="이 시간이 지나면 스스로 끝난다(시험용)")
    ap.add_argument("--index", type=Path, default=None, metavar="파일", help="내가 만든 검색 색인을 쓴다. OYER_LEX_INDEX_DB 와 같고, 공개한 것과 대조하지 않는다")
    ap.add_argument("--with-archive", action="store_true", help="판결문 전문이 든 원본 DB(약 2.4 GB)가 없으면 그것도 받는다")
    ap.add_argument("--no-download", action="store_true", help="자료가 없어도 스스로 받지 않는다. OYER_NO_AUTO_DOWNLOAD=1 과 같다")
    ap.add_argument("--version", action="version", version=f"oyer-lex {config.VERSION}")
    a = ap.parse_args()
    for h in a.allow_host:
        if not re.fullmatch(r"[A-Za-z0-9.-]+(?::\d{1,5})?", h):
            ap.error(f"--allow-host 값이 틀리다: {h}")
    if a.cards and not a.cards.is_file():
        ap.error("--cards 파일이 없다")
    if a.index and not a.index.is_file():
        ap.error("--index 파일이 없다")
    if a.index:
        config.INDEX_DB = a.index
    try:
        config.check_distinct(원본=config.ARCHIVE_DB, 색인=config.INDEX_DB, 학습기록=config.STUDY_DB)
        got = download.ensure(a.with_archive, a.no_download)
        if got == download.DAMAGED or got == download.FAILED and not (config.INDEX_DB.exists() or config.ARCHIVE_DB.exists()):
            return 2
        verify_index(config.INDEX_DB)                        # 받기에 실패한 까닭이 무엇이든, 확인하지 않은 색인은 들여다보지도 않는다
        again = build_index.outdated(config.INDEX_DB) if config.ARCHIVE_DB.exists() else None
        if again is not None:
            print("검색 색인이 없거나 옛 형식이라 새로 만듭니다. 잠시 걸립니다.", file=sys.stderr, flush=True)
            config.INDEX_DB = config.build_target()
            build_index.build(config.ARCHIVE_DB, config.INDEX_DB, config.today_kst(),
                              say=lambda s: print(s, file=sys.stderr, flush=True), **again)
        if config.same_path(config.INDEX_DB, config.local_index()):
            print(f"이 컴퓨터에서 만든 색인({config.INDEX_DB.name})을 씁니다. 공개한 색인과 대조하지 않았습니다.", file=sys.stderr, flush=True)
        app = open_app(a.cards)
    except (IndexMissing, IndexSwapped, config.PathCollision) as e:
        print(e, file=sys.stderr)
        return 2
    try:
        srv = LawServer(app, port=a.port, allow_hosts=a.allow_host, verbose=a.verbose)
    except BaseException as e:                     # 포트를 못 열면 열어 둔 DB 부터 닫는다
        app.close()
        if not isinstance(e, OSError):
            raise
        print(f"포트 {a.port} 를 열지 못했습니다. 다른 프로그램이 쓰고 있을 수 있습니다: {e.strerror or type(e).__name__}", file=sys.stderr)
        return 1
    try:
        return run(srv, a.max_seconds)
    finally:
        srv.server_close()
        app.close()


def open_app(cards: Path | None = None) -> App:
    """DB 를 차례로 연다. 뒤의 것이 실패하면 먼저 연 것을 닫는다."""
    with contextlib.ExitStack() as opened:
        legal = open_legal()
        opened.callback(legal.close)
        study = StudyDB()
        opened.callback(study.close)
        app = App(legal, study, OxCards(cards))
        opened.pop_all()
    return app


def run(srv: LawServer, max_seconds: int = 0) -> int:
    """신호나 시간 상한이 올 때까지 답한다. 닫는 일은 부른 쪽이 한다."""

    def stop(*_):
        threading.Thread(target=srv.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    if hasattr(signal, "SIGHUP"):                  # 터미널 창을 닫아도 기록(WAL)을 합치고 끝낸다
        signal.signal(signal.SIGHUP, stop)
    if max_seconds:
        t = threading.Timer(max_seconds, stop)
        t.daemon = True
        t.start()
    print(f"http://127.0.0.1:{srv.server_address[1]}/", flush=True)
    srv.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
