"""법전 읽기: 이어 읽기, 준용과 역참조, 개정 이력, 제자리 펼침, 법 전체 목록, 보기 설정, 옛 색인 갈아타기."""
import contextlib
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from urllib.parse import quote

from support import EVIL, ROOT, TODAY, ServerCase, config, free_archive, make_archive, needs_real
from test_reader_js import engine
import build_index
from legal_db import LegalDB, compare, heat
from legal_text import LawNames, find_cues, find_items, find_refs, mark_applies

NAMES = LawNames.build(["민법", "상법", "형법"])
WEB = {p.name: p.read_text("utf-8") for p in config.WEB_DIR.iterdir() if p.suffix in (".js", ".css", ".html")}
CSS = WEB["app.css"]


def add_codebook(path: Path) -> None:
    with contextlib.closing(sqlite3.connect(path)) as db:
        db.execute("INSERT INTO statutes VALUES(7,'연습법','법률',NULL)")
        put = lambda n, title, body, start="2001-01-01", end=None: db.execute(
            "INSERT INTO statute_versions VALUES(7,?,?,?,?,'9','일부개정',?,?)", (f"제{n}조", n * 100, title, f"제{n}조({title}) {body}", start, end))
        for n in range(1, 101):
            if n not in (10, 11, 12, 13, 14):
                put(n, "제목", f"{n}번째 글이다.")
        put(10, "준용규정", "①제20조 및 제21조의 규정은 이 경우에 준용한다.\n②제22조에 따라 준용되는 자는 신고한다.")
        put(11, "인용", f"제20조에 따른 신고를 한 자는 3년 이내에 다시 신고한다. 다만, 그러하지 아니하다. {EVIL}")
        put(12, "호", "①다음 각 호의 사람은 신고한다.\n1. 첫째 사람\n2. 제1호의 가족\n②제1항제2호의 사람은 뺀다.")
        put(13, "바뀐 글", f"①옛 글자가 있다. {EVIL}\n②그대로인 줄이다.", "2001-01-01", "2015-01-01")
        put(13, "바뀐 글", f"①새 글자가 있다. {EVIL}\n②그대로인 줄이다.\n③새로 생긴 줄이다.", "2015-01-01", "2027-06-01")
        put(13, "바뀐 글", "①앞날의 글이다.", "2027-06-01")
        db.execute("INSERT INTO statute_versions VALUES(7,'제14조',1400,NULL,'제14조 삭제 <2001.1.1>','9','일부개정','2001-01-01',NULL)")
        db.commit()


def refs_of(text, law="민법", sort=100, para=None, have=frozenset()):
    refs = find_refs(text, NAMES, law, sort, para)
    refs += find_items(text, refs, law, sort, para, have)
    refs.sort(key=lambda r: r["s"])
    mark_applies(text, refs)
    return refs


class ReadingMarks(unittest.TestCase):
    def applied(self, text):
        return [text[r["s"]:r["e"]] for r in refs_of(text) if r.get("apply")]

    def test_borrowed_articles(self):
        for text, want in {
            "제213조, 제214조의 규정은 지역권에 준용한다.": ["제213조", "제214조"],
            "제10조를 준용한다.": ["제10조"], "제10조 및 제11조제2항을 준용한다.": ["제10조", "제11조제2항"],
            "이 경우에는 제5조의 예를 준용한다.": ["제5조"], "제5조부터 제9조까지의 규정을 준용한다.": ["제5조부터 제9조까지"],
            "제3조를 위반하면 무효다. 제7조는 이에 준용한다.": ["제7조"],
        }.items():
            with self.subTest(text):
                self.assertEqual(self.applied(text), want)

    def test_not_borrowed(self):
        for text in ("제10조에 따른 신고를 한다.", "제10조에 따라 준용되는 자는 신고한다.", "제10조를 적용한다.", "준용한다."):
            with self.subTest(text):
                self.assertEqual(self.applied(text), [])
        self.assertEqual(self.applied("제7조(제9조는 제외한다)를 준용한다."), ["제7조"])

    def test_items_of_the_same_article(self):
        have = {(1, "1"), (1, "2"), (2, "1")}
        got = lambda text, para: [(r["para"], r.get("item"), text[r["s"]:r["e"]]) for r in refs_of(text, para=para, have=have) if r["type"] == "para"]
        self.assertEqual(got("제1호의 가족", 1), [(1, "1", "제1호")])
        self.assertEqual(got("제1항제2호의 사람", 2), [(1, "2", "제1항제2호")])
        self.assertEqual(got("제9호의 사람", 1), [])                       # 없는 호는 잇지 않는다
        self.assertEqual(got("별표 제1호의 기준", 1), [])
        self.assertEqual([r for r in got("상법 제5조제1호의 사람", 1) if r[1]], [])   # 남의 호다

    def test_cues(self):
        got = lambda t: [(t[c["s"]:c["e"]], c["k"]) for c in find_cues(t)]
        self.assertEqual(got("3년 이내에 한다. 다만, 3분의 2 이상은 그러하지 아니하다."), [("3년 이내", "num"), ("다만,", "but"), ("3분의 2 이상", "num")])
        self.assertEqual(got("2015년 3월 4일 제10조 제2항"), [])
        self.assertEqual(got("이 일을 다만 한다"), [])

    def test_heat_is_monotonic(self):
        steps = [heat(n) for n in range(0, 3000)]
        self.assertEqual((steps[0], min(steps), steps == sorted(steps)), (0, 0, True))
        self.assertGreater(steps[1], 0)


class Compare(unittest.TestCase):
    def test_pieces_join_back_to_the_original(self):
        old, new = "①가 나 다\n②그대로\n③없어질 줄", "①가 라 다\n②그대로\n④새 줄 <b>"
        rows = compare(old, new)
        for side, text in (("old", old), ("new", new)):
            self.assertEqual("\n".join("".join(p["t"] for p in r[side]) for r in rows if r[side] is not None), text)
        self.assertEqual([p["t"].strip() for p in rows[0]["old"] if p.get("x")], ["나"])
        self.assertFalse(any(p.get("x") for p in rows[1]["old"] + rows[1]["new"]))
        self.assertEqual([(r["old"] is None, r["new"] is None) for r in rows[2:]], [(False, False)] if len(rows) == 3 else [(False, True), (True, False)])

    def test_same_and_empty(self):
        self.assertFalse(any(p.get("x") for r in compare("같다", "같다") for p in r["old"] + r["new"]))
        self.assertEqual("".join(p["t"] for r in compare("", "가") for p in r["new"] or [] if p.get("x")), "가")


class Codebook(ServerCase):
    """지어낸 작은 법전으로 새 길을 HTTP 로 부른다."""
    legal_today = staticmethod(lambda: TODAY)

    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory(prefix="oyer-lex-")
        cls.addClassCleanup(tmp.cleanup)
        cls.archive, cls.index = Path(tmp.name) / "a.db", Path(tmp.name) / "ix.sqlite"
        make_archive(cls.archive)
        add_codebook(cls.archive)
        build_index.build(cls.archive, cls.index, TODAY, say=lambda *_: None)

    def stream(self, law="연습법", **p):
        return self.get(f"/api/law/{quote(law)}/stream", **p)

    # 이어 읽기
    def test_stream_covers_every_article_once_both_ways(self):
        down, at = [], 0
        while at is not None:
            r = self.stream(from_sort=at, limit=7).json
            down += [a["sort"] for a in r["items"]]
            at = r["next"]
        self.assertEqual(down, [n * 100 for n in range(1, 101)])
        up, at = [], 999999
        while at is not None:
            r = self.stream(to_sort=at, limit=9, back=1).json
            up = [a["sort"] for a in r["items"]] + up
            at = r["prev"]
        self.assertEqual(up, down)

    def test_stream_keeps_to_the_range(self):
        r = self.stream(from_sort=2000, to_sort=2200).json
        self.assertEqual(([a["sort"] for a in r["items"]], r["next"]), ([2000, 2100, 2200], None))
        self.assertEqual(self.stream(from_sort=99999999).json["items"], [])

    def test_stream_limits_and_errors(self):
        self.assertEqual(len(self.stream().json["items"]), 20)
        self.assertEqual(len(self.stream(limit=60).json["items"]), 60)
        for bad in ({"limit": 0}, {"limit": 61}, {"limit": "x"}, {"from_sort": -1}, {"from_sort": "1;--"}, {"back": 2}):
            self.assertEqual(self.stream(**bad).status, 400, bad)
        self.assertEqual(self.stream(law="없는 법").status, 404)
        for path in ("/api/law//stream", "/api/law/a/b/stream", "/api/law/%2e%2e/stream", "/api/law/%ff/stream"):
            self.assertIn(self.call("GET", path).status, (400, 404), path)

    def test_stream_carries_everything_the_page_needs(self):
        self.ok("PUT", "/api/bookmark", {"ref": "a:연습법:1100", "on": True})
        a = self.stream(from_sort=1100, limit=1).json["items"][0]
        self.assertTrue(a["mine"]["bookmarked"])
        one = self.get("/api/article", law="연습법", sort=1100).json
        self.assertEqual([p["text"] for p in a["paras"]], [p["text"] for p in one["paras"]])
        self.assertEqual([c["k"] for c in a["paras"][0]["cues"]], ["num", "but"])
        self.assertTrue(self.stream(from_sort=1400, limit=1).json["items"][0]["deleted"])

    def test_markup_in_the_source_stays_data(self):
        """원문의 꺾쇠는 JSON 글자로만 나가고, 어떤 답도 HTML 로 읽히지 않는다."""
        for r in (self.stream(from_sort=1100, limit=3), self.get("/api/article/history", law="연습법", sort=1300), self.get("/api/backrefs", law="연습법", sort=2000)):
            self.assertEqual((r.status, r.headers["X-Content-Type-Options"]), (200, "nosniff"))
            self.assertTrue(r.headers["Content-Type"].startswith("application/json"))
            csp = r.headers["Content-Security-Policy"]
            self.assertIn("default-src 'none'", csp)
            self.assertIn("require-trusted-types-for 'script'", csp)
            self.assertNotRegex(csp, r"unsafe|https?:|\*")
        self.assertIn(EVIL, "".join(p["text"] for p in self.stream(from_sort=1100, limit=1).json["items"][0]["paras"]))

    # 준용과 역참조
    def test_backrefs_put_borrowing_articles_first(self):
        r = self.get("/api/backrefs", law="연습법", sort=2000).json
        self.assertEqual([(x["article"], x["apply"], x["mark"]) for x in r["items"]], [("제10조", True, "①"), ("제11조", False, "")])
        self.assertEqual([q["t"] for q in r["items"][0]["quote"] if q.get("hit")], ["제20조"])
        self.assertEqual(self.get("/api/article", law="연습법", sort=2000).json["backrefs"], 2)
        self.assertFalse(self.get("/api/backrefs", law="연습법", sort=2200).json["items"][0]["apply"])     # '제22조에 따라 준용되는'
        self.assertEqual(self.get("/api/backrefs", law="연습법", sort=5000).json, {"items": [], "next": None})
        self.assertEqual(self.get("/api/backrefs", law="없는 법", sort=100).status, 404)

    def test_inline_items(self):
        a = self.get("/api/article", law="연습법", sort=1200).json
        got = [(p["text"][r["s"]:r["e"]], r["para"], r["item"]) for p in a["paras"] for r in p.get("refs", []) if r.get("item")]
        self.assertEqual(got, [("제1호", 1, "1"), ("제1항제2호", 1, "2")])
        applies = [r.get("apply", False) for r in self.get("/api/article", law="연습법", sort=1000).json["paras"][0]["refs"]]
        self.assertEqual(applies, [True, True])

    # 개정 이력
    def test_history(self):
        r = self.get("/api/article/history", law="연습법", sort=1300).json
        self.assertEqual([(v["effective_from"], v["state"]) for v in r["versions"]], [("2027-06-01", "future"), ("2015-01-01", "now"), ("2001-01-01", "past")])
        self.assertEqual((r["diff"]["old"], r["diff"]["new"]), ("2001-01-01", "2015-01-01"))
        self.assertEqual([p["t"] for x in r["diff"]["rows"] for p in x["new"] or [] if p.get("x")][-1], "③새로 생긴 줄이다.")
        later = self.get("/api/article/history", law="연습법", sort=1300, old="2027-06-01").json["diff"]
        self.assertEqual((later["old"], later["new"]), ("2015-01-01", "2027-06-01"))
        self.assertEqual(self.get("/api/article", law="연습법", sort=1300).json["versions"], 3)
        self.assertIsNone(self.get("/api/article/history", law="연습법", sort=5000).json["diff"])
        self.assertEqual(self.get("/api/article/history", law="연습법", sort=77700).status, 404)

    def test_history_without_the_archive(self):
        away = self.archive.with_name("away.db")
        free_archive(self.app.legal)
        self.archive.replace(away)
        try:
            r = self.get("/api/article/history", law="연습법", sort=1300)
            self.assertEqual((r.status, r.json["versions"], r.json["diff"], r.json["archive_missing"]), (200, [], None, True))
            self.assertEqual(self.get("/api/article", law="연습법", sort=1300).json["versions"], 0)     # 열리지 않을 단추를 보이지 않는다
            self.assertEqual(self.stream().status, 200)
            self.assertFalse(self.get("/api/home").json["meta"]["archive_present"])
        finally:
            away.replace(self.archive)

    # 법 전체
    def test_law_list(self):
        r = self.get("/api/laws").json
        self.assertEqual((r["total"], r["kinds"]), (len(r["laws"]), [{"kind": "법률", "count": len(r["laws"])}]))
        self.assertEqual([x["law"] for x in self.get("/api/laws", q="연 습").json["laws"]], ["연습법"])
        self.assertEqual([x["law"] for x in self.get("/api/laws", q="민법전").json["laws"]], ["민법"])        # 줄임말 표
        self.assertEqual(self.get("/api/laws", kind="대통령령").json["laws"], [])
        self.assertEqual(self.get("/api/laws", q=EVIL).json["laws"], [])

    def test_toc_carries_counts(self):
        toc = self.get("/api/law", name="연습법").json
        self.assertEqual((toc["outline"], [s["count"] for s in toc["sections"]]), (False, [50, 50]))
        civil = self.get("/api/law", name="민법").json
        self.assertEqual((civil["outline"], civil["items"][0]["heat"]), (True, heat(civil["items"][0]["cases"])))


class Upgrade(unittest.TestCase):
    """새 판을 깔면 옛 형식의 색인을 스스로 다시 만들고, 공개 범위는 그대로 잇는다."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="oyer-lex-")
        self.addCleanup(self._tmp.cleanup)
        self.archive, self.index = Path(self._tmp.name) / "a.db", Path(self._tmp.name) / "ix.sqlite"
        make_archive(self.archive)

    def run_builder(self):
        env = {"PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1", "OYER_LEX_STUDY_DB": str(Path(self._tmp.name) / "s.sqlite")}
        return subprocess.run([sys.executable, "-B", str(ROOT / "build_index.py"), "--if-needed", "--archive", str(self.archive), "--out", str(self.index)],
                              env={**os.environ, **env}, capture_output=True, encoding="utf-8", timeout=60)

    def schema(self):
        with contextlib.closing(sqlite3.connect(self.index)) as db:
            return dict(db.execute("SELECT k, v FROM meta"))

    def test_old_index_is_rebuilt_once_with_the_same_scope(self):
        build_index.build(self.archive, self.index, TODAY, say=lambda *_: None, public_clean=False)
        with contextlib.closing(sqlite3.connect(self.index)) as db:
            db.execute("UPDATE meta SET v='5' WHERE k='schema'")
            db.execute("DROP TABLE sections")
            db.commit()
        self.assertEqual(build_index.outdated(self.index), {"public_clean": False, "exclude_source_ids": []})
        r = self.run_builder()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.schema()["schema"], self.schema()["public_clean"]), (build_index.SCHEMA_VERSION, "0"))
        stamp = self.index.stat().st_mtime_ns
        self.assertEqual((self.run_builder().returncode, self.index.stat().st_mtime_ns), (0, stamp))

    def test_missing_index_is_built_and_foreign_file_is_left_alone(self):
        self.assertEqual(build_index.outdated(self.index), {})
        self.assertEqual(self.run_builder().returncode, 0)
        self.index.write_bytes(b"not a database")
        self.assertIsNone(build_index.outdated(self.index))
        self.assertEqual((self.run_builder().returncode, self.index.read_bytes()), (0, b"not a database"))

    def test_old_index_without_the_archive_is_left_alone(self):
        build_index.build(self.archive, self.index, TODAY, say=lambda *_: None)
        with contextlib.closing(sqlite3.connect(self.index)) as db:
            db.execute("UPDATE meta SET v='5' WHERE k='schema'")
            db.commit()
        self.archive.rename(self.archive.with_name("away.db"))          # 윈도우에서도 옮길 수 있어야 한다(열린 채 두지 않는다)
        self.assertEqual((self.run_builder().returncode, self.schema()["schema"]), (0, "5"))


class Scale(unittest.TestCase):
    LAWS, PER_LAW = 2000, 5

    def test_two_thousand_laws(self):
        with tempfile.TemporaryDirectory(prefix="oyer-lex-") as tmp:
            archive, index = Path(tmp) / "a.db", Path(tmp) / "ix.sqlite"
            make_archive(archive)
            grow(archive, self.LAWS, self.PER_LAW)
            build_index.build(archive, index, TODAY, say=lambda *_: None)
            db = LegalDB(index, archive, today=lambda: TODAY)
            try:
                for name, run in timed_calls(db).items():
                    ms = []
                    for _ in range(5):
                        t = time.perf_counter()
                        self.assertTrue(run())
                        ms.append((time.perf_counter() - t) * 1000)
                    self.assertLess(sorted(ms)[2], 30, name)
                self.assertGreaterEqual(db.law_list()["total"], self.LAWS)
                self.assertEqual([x["law"] for x in db.law_list("가상법 1234호")["laws"]], ["가상법 1234호"])
                self.assertEqual({x["kind"] for x in db.law_list(kind="대통령령")["laws"]}, {"대통령령"})
            finally:
                db.close()


def grow(archive: Path, laws: int, per_law: int) -> None:
    with contextlib.closing(sqlite3.connect(archive)) as db:
        kinds = ("법률", "대통령령", "총리령", "대법원규칙")
        db.executemany("INSERT INTO statutes VALUES(?,?,?,NULL)", [(100 + i, f"가상법 {i}호", kinds[i % 4]) for i in range(laws)])
        db.executemany("INSERT INTO statute_versions VALUES(?,?,?,?,?,'1','제정','2001-01-01',NULL)", (
            (100 + i, f"제{n}조", n * 100, "신고", f"제{n}조(신고) ①제{max(1, n - 1)}조에 따른 신고는 3년 이내에 한다.\n②민법 제3조를 준용한다. 다만, 그러하지 아니하다.")
            for i in range(laws) for n in range(1, per_law + 1)))
        db.commit()


def timed_calls(db: LegalDB) -> dict:
    return {"목록": lambda: db.law_list()["laws"], "이름 찾기": lambda: db.law_list("가상법 77")["laws"], "차례": lambda: db.law_toc("가상법 1500호")["items"],
            "이어 읽기": lambda: db.stream("가상법 1500호", 0, 999999, 60)["items"], "역참조": lambda: db.backrefs("민법", 300)["items"],
            "조문": lambda: db.article("가상법 1500호", 300)}


class ViewSettings(unittest.TestCase):
    def vars_of(self, selector):
        body = CSS[CSS.index(selector):]
        return dict(re.findall(r"--([\w-]+):\s*([^;]+);", body[:body.index("}")]))

    @staticmethod
    def contrast(a, b):
        def light(c):
            rgb = [int(c[i:i + 2], 16) / 255 for i in (1, 3, 5)]
            r, g, b = (x / 12.92 if x <= .03928 else ((x + .055) / 1.055) ** 2.4 for x in rgb)
            return .2126 * r + .7152 * g + .0722 * b
        hi, lo = sorted((light(a), light(b)), reverse=True)
        return (hi + .05) / (lo + .05)

    def test_paper_and_light_colours(self):
        sepia, light = self.vars_of('[data-theme="sepia"]'), self.vars_of('[data-theme="light"]')
        self.assertEqual((sepia["bg"], sepia["ink"], light["bg"]), ("#F6F1E3", "#231F18", "#FAF8F4"))
        for name, v in (("sepia", sepia), ("light", light)):
            for ink in ("ink", "soft"):
                self.assertGreaterEqual(self.contrast(v[ink], v["bg"]), 4.5, f"{name} {ink}")
                self.assertGreaterEqual(self.contrast(v[ink], v["raise"]), 4.5, f"{name} {ink} raise")

    def test_type_choices_are_local(self):
        self.assertNotIn("@font-face", CSS)
        self.assertRegex(CSS, r"serif: [^;]*(?:Batang|바탕)[^;]*serif;")          # 윈도우에 든 명조
        for lead in ("1.55", "1.75", "1.95"):
            self.assertIn(lead, CSS)
        for i in "1234":
            self.assertTrue(i == "2" or f'data-size="{i}"' in CSS, i)

    def test_wide_screen_is_split_and_narrow_is_not(self):
        wide = CSS[CSS.index("@media (min-width: 1024px)"):]
        self.assertIn('[data-split="1"]', wide[:wide.index("\n}")])
        self.assertIn(".sheet[data-side]", wide[:wide.index("\n}")])
        self.assertRegex(CSS, r"\.read \{ overflow-anchor: none; \}")           # 붙은 만큼 끌려 내려가지 않게

    def test_no_flash_and_every_file_is_served(self):
        html = WEB["index.html"]
        self.assertLess(html.index("/theme.js"), html.index("/app.css"))
        self.assertNotRegex(re.search(r"<script[^>]*theme\.js[^>]*>", html)[0], r"defer|async|module")
        for name in ("read.js", "toc.js"):
            self.assertIn(f'"/{name}"', WEB["sw.js"])

    @unittest.skipUnless(engine(), "JavaScript 실행기가 없다")
    def test_theme_script(self):
        code = """
const out = typeof print === "function" ? print : console.log;
const g = globalThis, mem = new Map(Object.entries({ theme: "sepia", font: "serif", lead: "9", size: "4" }));
const meta = { content: "" };
g.window = g;
g.document = { documentElement: { dataset: {} }, querySelector: () => meta };
Object.defineProperty(g, "localStorage", { configurable: true, value: { getItem: (k) => mem.get(k) ?? null, setItem: (k, v) => mem.set(k, v) } });
const load = () => { %s };
load();
const d = document.documentElement.dataset;
out(JSON.stringify(d) + meta.content);
lexView.set("theme", "light"); lexView.set("font", "<x>");
out([d.theme, d.font, mem.get("theme"), mem.get("font"), meta.content].join());
Object.defineProperty(g, "localStorage", { get() { throw new Error("막힘"); } });
document.documentElement.dataset = {};
load(); lexView.set("lead", "3");
out(lexView.get("theme") + lexView.get("lead"));
""" % WEB["theme.js"].replace('"use strict";', "")
        with tempfile.TemporaryDirectory(prefix="oyer-lex-") as tmp:
            (Path(tmp) / "main.mjs").write_text(code, "utf-8")
            r = subprocess.run([*engine(), "main.mjs"], cwd=tmp, capture_output=True, encoding="utf-8", timeout=60)
        self.assertEqual(r.stdout.split(), [
            '{"theme":"sepia","font":"serif","lead":"2","size":"4","cue":"0","mode":"one"}#F6F1E3', "light,gothic,light,gothic,#FAF8F4", "dark3"], r.stderr)


class Syntax(unittest.TestCase):
    def test_every_script_parses(self):
        """node 가 있으면 node --check, 없으면 jsc 로 읽어 본다. 모듈은 .mjs 로 옮겨 모듈 문법으로 읽힌다."""
        run = engine()
        if not run:
            self.skipTest("JavaScript 실행기가 없다")
        node = Path(run[0]).stem.lower() == "node"
        with tempfile.TemporaryDirectory(prefix="oyer-lex-") as tmp:
            for name, text in WEB.items():
                if not name.endswith(".js"):
                    continue
                module = re.search(r"^(?:import|export)\b", text, re.M) is not None
                target = Path(tmp) / (name[:-3] + (".mjs" if module else ".cjs"))
                target.write_text(text, "utf-8")
                if node:
                    r = subprocess.run([*run, "--check", target.name], cwd=tmp, capture_output=True, encoding="utf-8", timeout=60)
                    self.assertEqual(r.returncode, 0, f"{name}\n{r.stderr}")
                elif not module:                          # jsc 는 읽기만 하는 길이 없다. 모듈이 아닌 것은 함수 몸으로 싸서 읽는다
                    (Path(tmp) / "c.js").write_text(f"function f() {{\n{text}\n}}\n", "utf-8")
                    r = subprocess.run([run[0], "c.js"], cwd=tmp, capture_output=True, encoding="utf-8", timeout=60)
                    self.assertEqual(r.returncode, 0, f"{name}\n{r.stdout}{r.stderr}")

    def test_imports_name_real_exports(self):
        """없는 이름을 들여오면 화면 전체가 뜨지 않는다. node 없이도 잡는다."""
        exports = {n: set(re.findall(r"^export (?:async )?(?:function|const|let|class) ([\w$]+)", t, re.M)) for n, t in WEB.items() if n.endswith(".js")}
        for name, text in WEB.items():
            for names, source in re.findall(r"^import \{([^}]+)\} from \"\./([\w.]+)\"", text, re.M):
                want = {x.strip().split(" as ")[0] for x in names.split(",") if x.strip()}
                self.assertLessEqual(want, exports[source], f"{name} ← {source}")


@needs_real
class RealCodebook(ServerCase):
    def test_streaming_the_civil_code_is_fast_and_complete(self):
        at, seen, ms = 0, [], []
        while at is not None:
            t = time.perf_counter()
            r = self.get(f"/api/law/{quote('민법')}/stream", from_sort=at, limit=20)
            ms.append((time.perf_counter() - t) * 1000)
            seen += [a["sort"] for a in r.json["items"]]
            at = r.json["next"]
        toc = self.get("/api/law", name="민법").json
        self.assertEqual(seen, [i["sort"] for i in toc["items"]])
        self.assertLess(sorted(ms)[len(ms) // 2], 30)

    def test_known_borrowings_and_history(self):
        a = self.get("/api/article", law="민법", sort=29000).json
        self.assertIn(21300, [r["sort"] for p in a["paras"] for r in p["refs"] if r.get("apply")])
        r = self.get("/api/backrefs", law="민법", sort=21300).json["items"]
        self.assertTrue(r[0]["apply"])
        self.assertIn("제290조", [x["article"] for x in r if x["apply"]])
        h = self.get("/api/article/history", law="국세기본법", sort=4500).json
        self.assertGreaterEqual(len(h["versions"]), 2)
        now, base = h["versions"][[v["state"] for v in h["versions"]].index("now")], next(v for v in h["versions"] if v["effective_from"] == h["diff"]["old"])
        for side, v in (("new", now), ("old", base)):
            self.assertEqual("\n".join("".join(p["t"] for p in x[side]) for x in h["diff"]["rows"] if x[side] is not None), v["body"].replace("\r", ""))


if __name__ == "__main__":
    unittest.main()
