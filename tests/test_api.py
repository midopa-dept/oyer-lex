"""실제 색인과 원본으로 띄운 서버에 HTTP 로 묻는다. 내 기록만 임시 폴더에 쓴다."""
import gzip
import hashlib
import json
import socket
import sqlite3
import unittest
from datetime import timedelta
from urllib.parse import quote

from support import EVIL, JSON_HEAD, ServerCase, config, needs_real
from server import MAX_BODY, STATIC, LawServer

A = "a:민법:10700"


def sidecars():
    return sorted(p.name for p in config.ARCHIVE_DB.parent.iterdir() if p.name.startswith(config.ARCHIVE_DB.name))


@needs_real
class Reading(ServerCase):
    def find(self, q, **k):
        r = self.get("/api/search", q=q, **k)
        self.assertEqual(r.status, 200)
        return r.json

    def test_search_kinds(self):
        d = self.find("민752")["direct"]
        self.assertEqual((d["law"], d["article"], d["title"]), ("민법", "제752조", "생명침해로 인한 위자료"))
        self.assertEqual(self.find("상335의3")["direct"]["article"], "제335조의3")
        self.assertEqual(self.find("민법 제107조 제1항")["direct"]["para"], 1)
        self.assertIn("2000다38718", self.find("2000다38718")["decisions"][0]["case_no"])
        self.assertTrue(self.find("2013헌다1")["exact"])
        self.assertEqual(self.find("주임법")["law_hit"]["law"], "주택임대차보호법")
        self.assertEqual(self.find("3", law="상법")["direct"]["law"], "상법")
        self.assertEqual([x["sort"] for x in self.find("민752의2")["near"]], [75200, 75300])

    def test_keyword(self):
        r = self.find("소멸시효 중단")
        self.assertIn("제168조", [a["article"] for a in r["articles"] if a["law"] == "민법"])
        self.assertTrue(r["decisions"] and r["next"])
        self.assertTrue(r["decisions"][0]["en_banc"])
        self.assertFalse(any(d["unverified"] for d in r["decisions"]))
        self.assertEqual({a["law"] for a in self.find("민법 취소")["articles"]}, {"민법"})
        self.assertTrue(self.find("상계")["articles"])                          # 두 글자 낱말

    def test_odd_input_is_harmless(self):
        for q in ("' OR 1=1 --", '"', "a*b NEAR/2", "%00", "\x00", "💥", "가" * 3000, EVIL, "1", "ㄱ"):
            with self.subTest(q[:12]):
                self.assertEqual(self.get("/api/search", q=q).status, 200)
        self.assertEqual(self.call("GET", "/api/search?q=%ff").status, 400)
        self.assertEqual(self.get("/api/search", q="가", scope="x").status, 400)

    def test_article(self):
        a = self.get("/api/article", law="민법", sort=10700).json
        self.assertEqual((a["title"], a["place"], a["prev"]["sort"], a["next"]["sort"]), ("진의 아닌 의사표시", "제1편 총칙 › 제5장 법률행위 › 제2절 의사표시", 10600, 10800))
        ref = a["paras"][1]["refs"][0]
        self.assertEqual((ref["type"], ref["para"], a["paras"][1]["text"][ref["s"]:ref["e"]]), ("para", 1, "전항"))
        self.assertIn("대항하지 못한다", [a["paras"][1]["text"][v["s"]:v["e"]] for v in a["paras"][1]["veils"]])
        self.assertGreater(a["linked"], 0)
        for bad, code in (({"law": "민법", "sort": "x"}, 400), ({"law": "민법"}, 400), ({"law": "없는법", "sort": 100}, 404), ({"law": "민법", "sort": 999900}, 404)):
            self.assertEqual(self.get("/api/article", **bad).status, code)

    def test_peek_range_and_toc(self):
        r = self.get("/api/peek", law="민법", sort=64300, to=64700).json
        self.assertEqual([x["article"] for x in r["items"]], ["제643조", "제644조", "제645조", "제646조", "제647조"])
        toc = self.get("/api/law", name="민법").json
        self.assertEqual([(s["level"], s["label"], s["from"], s["to"]) for s in toc["sections"][:2]],
                         [(1, "제1편 총칙", 100, 18400), (2, "제1장 통칙", 100, 200)])
        self.assertEqual(self.get("/api/law", name="없는 법").status, 404)

    def test_linked_order_and_paging(self):
        seen, cur, flags = [], None, []
        for _ in range(40):
            r = self.get("/api/linked", law="민법", sort=10700, **({"cursor": cur} if cur else {})).json
            seen += [(x["case_no"], x["date"]) for x in r["items"]]
            flags += [(x["moved"], not x["en_banc"]) for x in r["items"]]
            cur = r["next"]
            if not cur:
                break
        self.assertEqual(len(seen), len(set(seen)))
        self.assertEqual(len(seen), self.get("/api/article", law="민법", sort=10700).json["linked"])
        self.assertEqual(flags, sorted(flags))                                  # 전합이 앞

    def test_decision(self):
        full = self.get("/api/search", q="2000다38718").json["decisions"][0]
        d = self.get("/api/decision", court=full["court"], no=full["case_no"], date=full["date"]).json
        self.assertGreater(sum(len(p["text"]) for s in d["sections"] for p in s["paras"]), 500)
        self.assertTrue(d["source_url"].startswith("https://www.law.go.kr/"))
        b = self.get("/api/brief", court=full["court"], no=full["case_no"], date=full["date"]).json
        self.assertTrue(b["units"] or b["holdings"] or b["issues"])
        self.assertEqual(self.get("/api/decision", court="대법원", no="1전1", date="2000-01-01").status, 404)

    def test_home(self):
        h = self.get("/api/home").json
        self.assertEqual([c["short"] for c in h["chips"]], ["민", "상", "민소", "형", "형소", "헌", "행소"])
        self.assertFalse(h["status"]["index_stale"])


@needs_real
class Writing(ServerCase):
    def art(self):
        return self.get("/api/article", law="민법", sort=10700).json

    def test_highlight_crud(self):
        t = self.art()["paras"][0]["text"]
        i = self.ok("POST", "/api/highlight", {"ref": A, "para": 0, "s": 0, "e": 5, "kind": "요건", "quote": t[:5]})["id"]
        self.assertEqual(self.art()["mine"]["highlights"][0]["quote"], t[:5])
        self.assertEqual(self.get("/api/mine").json["highlights"][0]["target"]["article"], "제107조")
        self.assertEqual(self.call("POST", "/api/highlight", {"ref": A, "para": 0, "s": 0, "e": 5, "kind": "요건", "quote": "다른 글"}).status, 409)
        self.assertEqual(self.call("POST", "/api/highlight", {"ref": A, "para": 0, "s": 0, "e": 5, "kind": "분홍", "quote": t[:5]}).status, 400)
        self.ok("DELETE", "/api/highlight", {"id": i})
        self.assertEqual(self.call("DELETE", "/api/highlight", {"id": i}).status, 404)

    def test_note_crud_and_conflict(self):
        n = self.ok("PUT", "/api/note", {"ref": A, "body": "메모", "base": None})["note"]
        r = self.call("PUT", "/api/note", {"ref": A, "body": "늦은 메모", "base": None})
        self.assertEqual((r.status, r.json["current"]["body"]), (409, "메모"))
        self.assertIsNone(self.ok("PUT", "/api/note", {"ref": A, "body": "", "base": n["updated_at"]})["note"])
        self.assertEqual(self.call("PUT", "/api/note", {"ref": "a:민법:999900", "body": "x", "base": None}).status, 404)

    def test_bookmark_and_history(self):
        d = self.get("/api/search", q="2000다38718").json["decisions"][0]
        ref = f"p:{d['court']}:{d['case_no']}:{d['date']}"
        self.assertTrue(self.ok("PUT", "/api/bookmark", {"ref": ref, "on": True})["bookmarked"])
        self.ok("POST", "/api/history", {"ref": ref})
        self.ok("POST", "/api/history", {"ref": A})
        self.assertEqual(self.get("/api/recent-cases").json["recent"][0]["target"]["case_no"], d["case_no"])
        self.assertEqual(self.get("/api/home").json["recent"][0]["target"]["title"], "진의 아닌 의사표시")
        self.assertFalse(self.ok("PUT", "/api/bookmark", {"ref": ref, "on": False})["bookmarked"])

    def test_review_round(self):
        self.ok("PUT", "/api/review-item", {"ref": A, "reason": "주의", "cue": "농담으로 한 약속"})
        self.assertEqual(self.get("/api/review").json["items"], [])
        self.day[0] += timedelta(1)
        it = self.get("/api/review").json["items"][0]
        self.assertEqual((it["cue"], it["target"]["article"]), ("농담으로 한 약속", "제107조"))
        r = self.ok("POST", "/api/review/grade", {"ref": A, "grade": "sure"})
        self.assertGreaterEqual(r["interval_days"], 2)
        self.ok("POST", "/api/review/undo", {"log_id": r["log_id"]})
        self.assertEqual(self.call("POST", "/api/review/undo", {"log_id": r["log_id"]}).status, 409)
        self.assertEqual(self.call("POST", "/api/review/grade", {"ref": A, "grade": "easy"}).status, 400)
        self.assertEqual(self.call("POST", "/api/review-item/resume", {"ref": A}).status, 404)
        self.assertTrue(self.ok("DELETE", "/api/review-item", {"ref": A})["removed"])
        self.assertEqual(self.get("/api/review").json["total"], 0)

    def test_markdown_export(self):
        t = self.art()["paras"][0]["text"]
        self.ok("POST", "/api/highlight", {"ref": A, "para": 0, "s": 0, "e": 5, "kind": "예외", "quote": t[:5]})
        self.ok("PUT", "/api/note", {"ref": A, "body": "- 내 메모\n- 둘째", "base": None})
        self.ok("PUT", "/api/review-item", {"ref": A})
        r = self.get("/api/export.md")
        text = r.body.decode()
        self.assertTrue(r.headers["Content-Type"].startswith("text/markdown"))
        self.assertIn("attachment", r.headers["Content-Disposition"])
        for want in ("## 민법 제107조(진의 아닌 의사표시)", f"- **예외·단서** {t[:5]}", "- 내 메모\n- 둘째", "복습(주의, 다음 2026-12-30)"):
            self.assertIn(want, text)

    def test_script_text_stays_text(self):
        self.ok("PUT", "/api/note", {"ref": A, "body": EVIL, "base": None})
        r = self.get("/api/article", law="민법", sort=10700)
        self.assertEqual(r.json["mine"]["note"]["body"], EVIL)
        self.assertEqual((r.headers.get_content_type(), r.headers["X-Content-Type-Options"]), ("application/json", "nosniff"))
        for path in ("/", "/api/export.md"):
            self.assertNotEqual((self.get(path).headers.get_content_type(), EVIL.encode() in self.get(path).body), ("text/html", True))
        r = self.get("/api/law", name=EVIL)
        self.assertNotIn(b"<script", r.body)


@needs_real
class Guards(ServerCase):
    BM = {"ref": A, "on": True}

    def put(self, **head):
        return self.call("PUT", "/api/bookmark", self.BM, {k: v for k, v in {**JSON_HEAD, **head}.items() if v is not None}).status

    def test_cross_site_writes_are_refused(self):
        self.assertEqual(self.put(**{"X-Requested-With": None}), 403)
        self.assertEqual(self.put(Origin="https://evil.example"), 403)
        self.assertEqual(self.put(Origin="null"), 403)
        self.assertEqual(self.put(Origin=f"http://127.0.0.1:{self.port + 1}"), 403)
        self.assertEqual(self.put(**{"Sec-Fetch-Site": "cross-site"}), 403)
        self.assertEqual(self.put(**{"Sec-Fetch-Site": "same-site"}), 403)
        self.assertEqual(self.put(**{"Content-Type": "text/plain"}), 415)
        self.assertEqual(self.get("/api/mine").json["bookmarks"], [])
        self.assertEqual(self.put(Origin=f"http://{self.host}", **{"Sec-Fetch-Site": "same-origin"}), 200)

    def test_tailscale_name(self):
        h = {"Host": "law.example.ts.net", "Origin": "https://law.example.ts.net"}
        self.assertEqual(self.put(**h), 200)
        self.assertEqual(self.put(**{**h, "Origin": "https://other.ts.net"}), 403)

    def test_unknown_host(self):
        for host in ("evil.example", f"evil.example:{self.port}", "127.0.0.1", ""):
            self.assertEqual(self.call("GET", "/api/home", headers={"Host": host}).status, 421, host)

    def test_body_limits_and_shape(self):
        self.assertEqual(self.call("PUT", "/api/bookmark", raw=b"{").status, 400)
        self.assertEqual(self.call("PUT", "/api/bookmark", raw=b"[1]").status, 400)
        self.assertEqual(self.call("PUT", "/api/bookmark", raw=b"\xff\xfe").status, 400)
        self.assertEqual(self.call("PUT", "/api/bookmark", {"ref": 3, "on": True}).status, 400)
        self.assertEqual(self.call("PUT", "/api/note", headers={**JSON_HEAD, "Content-Length": str(MAX_BODY + 1)}, raw=b"").status, 413)
        self.assertEqual(self.call("DELETE", "/api/highlight", {"id": True}).status, 400)

    def test_methods_and_paths(self):
        for method, path in (("GET", "/../server.py"), ("GET", "/server.py"), ("GET", "/data/study_state.sqlite"), ("GET", "/%2e%2e/config.py"),
                             ("GET", "/api/bookmark"), ("POST", "/api/home"), ("DELETE", "/api/note"), ("GET", "//evil.example/")):
            with self.subTest(path):
                self.assertEqual(self.call(method, path, {} if method != "GET" else None).status, 404)
        self.assertEqual(self.call("PATCH", "/api/note", {}).status, 501)

    def test_headers_everywhere(self):
        for path in ("/", "/app.js", "/api/home", "/api/none"):
            h = self.get(path).headers
            csp = h["Content-Security-Policy"]
            for want in ("default-src 'none'", "script-src 'self'", "frame-ancestors 'none'", "require-trusted-types-for 'script'"):
                self.assertIn(want, csp)
            for never in ("unsafe-inline", "unsafe-eval", "http:", "https:", "*"):
                self.assertNotIn(never, csp)
            self.assertEqual((h["X-Frame-Options"], h["Referrer-Policy"], h["Cross-Origin-Resource-Policy"]), ("DENY", "no-referrer", "same-origin"))
            self.assertIsNone(h["Access-Control-Allow-Origin"])
        self.assertEqual(self.get("/api/home").headers["Cache-Control"], "no-store")

    def test_errors_hide_internals(self):
        self.app.legal.status = lambda: 1 / 0
        self.srv.RequestHandlerClass.log_error, keep = lambda *a: None, self.srv.RequestHandlerClass.log_error
        try:
            r = self.get("/api/home")
        finally:
            self.srv.RequestHandlerClass.log_error = keep
        self.assertEqual(r.status, 500)
        self.assertNotIn("ZeroDivision", r.body.decode())

    def test_loopback_only(self):
        self.assertEqual(self.srv.server_address[0], "127.0.0.1")
        for host in ("0.0.0.0", "192.0.2.2", "203.0.113.7", "::"):
            with self.assertRaises(ValueError):
                LawServer(self.app, host=host, port=0)


@needs_real
class Pwa(ServerCase):
    def test_every_file_is_served(self):
        for path, (_, ctype) in STATIC.items():
            r = self.get(path)
            self.assertEqual((r.status, r.headers["Content-Type"]), (200, ctype), path)
            self.assertTrue(r.body)

    def test_manifest(self):
        m = json.loads(self.get("/manifest.webmanifest").body)
        self.assertEqual((m["display"], m["start_url"], m["lang"]), ("standalone", "/#/", "ko"))
        for i in m["icons"]:
            r = self.get(i["src"])
            self.assertEqual((r.status, r.headers["Content-Type"]), (200, i["type"]))
            if i["type"] == "image/png":
                w, h = (int.from_bytes(r.body[k:k + 4], "big") for k in (16, 20))
                self.assertEqual(f"{w}x{h}", i["sizes"])

    def test_service_worker(self):
        r = self.get("/sw.js")
        text = r.body.decode()
        self.assertIn(f"oyer-lex-shell-{self.app.version}", text)
        self.assertNotIn("__VERSION__", text)
        self.assertEqual(r.headers["Cache-Control"], "no-cache")
        files = json.loads("[" + text.split("const FILES = [")[1].split("];")[0] + "]")
        self.assertLessEqual(set(files), set(STATIC))
        self.assertLessEqual({p for p in STATIC if p.endswith((".js", ".css")) and p != "/sw.js"}, set(files))

    def test_gzip_etag_head(self):
        r = self.call("GET", "/app.js", headers={"Accept-Encoding": "gzip"})
        self.assertEqual(gzip.decompress(r.body), (config.WEB_DIR / "app.js").read_bytes())
        self.assertEqual(self.call("GET", "/app.js", headers={"If-None-Match": r.headers["ETag"]}).status, 304)
        self.assertEqual(self.call("HEAD", "/").body, b"")


@needs_real
class ReadOnly(ServerCase):
    """읽고 쓰는 요청을 다 돌린 뒤에도 원본 DB 가 한 바이트도 바뀌지 않는다."""

    @staticmethod
    def sha() -> str:
        with config.ARCHIVE_DB.open("rb") as f:
            return hashlib.file_digest(f, "sha256").hexdigest()

    def test_archive_is_untouched(self):
        st = config.ARCHIVE_DB.stat()
        before = (st.st_size, st.st_mtime_ns, st.st_ino, sidecars(), self.sha())
        for path in ("/api/home", f"/api/search?q={quote('취소')}", f"/api/article?law={quote('민법')}&sort=39000",
                     f"/api/linked?law={quote('민법')}&sort=39000", f"/api/search?q={quote('2000다38718')}"):
            self.assertEqual(self.get(path).status, 200)
        d = self.get("/api/search", q="2013헌다1").json["decisions"][0]
        self.assertEqual(self.get("/api/decision", court=d["court"], no=d["case_no"], date=d["date"]).status, 200)
        self.ok("PUT", "/api/note", {"ref": A, "body": "메모", "base": None})
        with self.app.legal._archive() as c:
            for sql in ("CREATE TABLE t(x)", "DELETE FROM decisions WHERE decision_id=-1", "PRAGMA user_version=9"):
                with self.assertRaises(sqlite3.OperationalError):
                    c.execute(sql)
        st = config.ARCHIVE_DB.stat()
        self.assertEqual(before, (st.st_size, st.st_mtime_ns, st.st_ino, sidecars(), self.sha()))

    def test_index_integrity(self):
        con = sqlite3.connect(config.db_uri(config.INDEX_DB, "mode=ro"), uri=True)
        self.addCleanup(con.close)
        self.assertEqual(con.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        self.assertEqual(con.execute("SELECT v FROM meta WHERE k='astral_articles'").fetchone()[0], "0")


class Closing(unittest.TestCase):
    @needs_real
    def test_port_is_free_after_teardown(self):
        case = Reading("test_home")
        case.setUp()
        port = case.port
        case.tearDown()
        with socket.socket() as s:
            self.assertNotEqual(s.connect_ex(("127.0.0.1", port)), 0)


if __name__ == "__main__":
    unittest.main()
