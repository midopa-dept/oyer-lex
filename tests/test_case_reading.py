"""판례 읽기: 의견 나누기, 강조 위치, 인용한 후속 판례, 바뀐 판례, 읽던 자리, 예전 기록 DB."""
import hashlib
import json
import os
import random
import re
import sqlite3
import stat
import tempfile
import time
import unittest
from datetime import date
from pathlib import Path

from support import EVIL, FULL_BODY, JSON_HEAD, RULE, TODAY, ServerCase, StudyDB, config, full_index, has_prec, make_archive, needs_real
import build_index
from legal_db import LegalDB, _split_body
from legal_text import LawNames, cut_utf16, find_cases, find_refs, parse_query, quoted_dates, to_utf16, utf16_at
from study_db import StudyError, parse_ref, reanchor

FULL = ("대법원", "2003다20, 2003다21", "2003-05-01")
OLD = ("대법원", "2001다10", "2001-05-01")
P = "p:대법원:2000다38718:2001-05-08"
SPANS = ("refs", "keys", "signs", "veils")


def spans_ok(case, p):
    """위치가 글 안에 있고, 같은 종류끼리 겹치지 않는다."""
    for name in SPANS:
        end = 0
        for x in p.get(name, []):
            case.assertTrue(end <= x["s"] < x["e"] <= utf16_at(p["text"], len(p["text"])), (name, x, p["text"][:80]))
            end = x["e"]
    for z in p.get("zones", []):
        case.assertTrue(0 <= z["s"] < z["e"] <= utf16_at(p["text"], len(p["text"])))


def nothing_lost(case, body, sections):
    """문단은 원문에 그 순서대로 있고, 문단 사이에는 【제목】과 빈칸만 있다.

    맨 앞의 '# 제목' 과 '출처:' 줄만 빼고 견준다. 본문 속의 '# ' 줄은 판결의 글이라 빼지 않는다.
    """
    lead = re.match(r"\s*# .*\n(?:(?!【|출처: ).*\n)*출처: http.*(?:\n|$)", body)
    if lead:
        body = "\n".join(x for x in lead[0].split("\n") if not x.startswith(("# ", "출처: http"))) + body[lead.end():]
    at = 0
    gaps = []
    for s in sections:
        for p in s["paras"]:
            i = body.find(p["text"], at)
            while i >= 0 and body.count("【", at, i) > body.count("】", at, i):      # 【원고】 안의 '원고' 는 건너뛴다
                i = body.find(p["text"], i + 1)
            case.assertGreaterEqual(i, 0, p["text"][:60])
            gaps.append(body[at:i])
            at = i + len(p["text"])
    gaps.append(body[at:])
    for g in gaps:
        heads = re.findall(r"【[^】]{1,60}】|\[\s*(?:주\s*문|이\s*유)\s*\]", g)       # 제목은 글이 아니라 구역의 머리로 간다
        case.assertEqual(re.sub("|".join(map(re.escape, heads)) or r"(?!)", "", g).strip(), "")
        for x in heads:
            if x[0] == "[":
                case.assertIn(re.sub(r"[\s\[\]]", "", x), {re.sub(r"\s", "", s["head"]) for s in sections})


class Made(unittest.TestCase):
    """지어낸 원본으로 본다."""
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="oyer-lex-")
        d = Path(cls.tmp.name)
        cls.archive, index = d / "a.db", d / "ix.sqlite"
        make_archive(cls.archive)
        cls.before = hashlib.sha256(cls.archive.read_bytes()).hexdigest()
        build_index.build(cls.archive, index, TODAY, say=lambda *_: None, public_clean=False)
        cls.db = LegalDB(index, cls.archive, today=lambda: TODAY)
        cls.d = cls.db.decision(*FULL)

    @classmethod
    def tearDownClass(cls):
        cls.db.close()
        same = hashlib.sha256(cls.archive.read_bytes()).hexdigest() == cls.before
        cls.tmp.cleanup()
        assert same, "원본이 바뀌었다"

    def sec(self, kind):
        return [s for s in self.d["sections"] if s["kind"] == kind]

    def test_sections_and_opinions(self):
        self.assertEqual([(s["head"], s["kind"], s["law"]) for s in self.d["sections"]],
                         [("판시사항", "issue", True), ("판결요지", "holding", True), ("주 문", "order", True), ("이 유", "reason", True), ("반대의견", "opinion", False)])
        self.assertEqual((self.sec("reason")[0]["title"], self.sec("opinion")[0]["title"], self.sec("opinion")[0]["authors"]), ("다수의견", "반대의견", "대법관 갑, 대법관 을"))
        self.assertTrue(self.d["many_opinions"])

    def test_text_is_the_source(self):
        nothing_lost(self, FULL_BODY, self.d["sections"])
        for s in self.d["sections"]:
            for p in s["paras"]:
                spans_ok(self, p)

    def test_keys_point_at_the_holding(self):
        hits = [(p["text"], k) for p in self.sec("reason")[0]["paras"] for k in p.get("keys", [])]
        self.assertEqual(len(hits), 1)
        self.assertIn(RULE, hits[0][0][hits[0][1]["s"]:hits[0][1]["e"]])
        self.assertEqual(self.d["units"][hits[0][1]["u"]]["label"], "[1]")
        self.assertTrue(any(p.get("keys") for p in self.sec("opinion")[0]["paras"]))

    def test_veils_and_outline(self):
        issue, holding = self.sec("issue")[0]["paras"][0], self.sec("holding")[0]["paras"][0]
        self.assertEqual([issue["text"][v["s"]:v["e"]] for v in issue["veils"]], ["(적극)"])
        self.assertTrue(holding["veils"])
        self.assertFalse(any("veils" in p for p in self.sec("reason")[0]["paras"]))
        rows = [(x["t"], x["label"]) for x in self.d["outline"]]
        self.assertIn(("head", "1. 상고이유 제1점"), rows)
        self.assertIn(("opinion", "반대의견"), rows)
        zones = {x.get("zone") or x["t"] for x in self.d["outline"]}
        self.assertTrue({"lower", "wrong"} <= zones)

    def test_links_inside_body_and_brief(self):
        refs = [r for p in self.sec("reason")[0]["paras"] for r in p["refs"]]
        self.assertEqual([(r["type"], r.get("case_no") or r["sort"]) for r in refs], [("article", 300), ("case", "2001다10")])
        b = self.db.decision_brief(*FULL, None, None)
        self.assertIn("question_refs", b["units"][0])
        own = self.db.decision_brief(*OLD, None, None)
        self.assertEqual([len(u["holding_refs"]) for u in own["units"]], [0, 0])

    def test_badges_and_changes(self):
        self.assertEqual((self.d["en_banc"], self.d["gazette"], self.d["gazette_ref"]), (True, True, "공2003상, 100"))
        self.assertEqual([(x["case_no"], x["how"]) for x in self.d["changes"]], [("2001다10", "폐기")])
        old = self.db.decision(*OLD)
        self.assertEqual((old["changed"], old["changed_by"][0]["case_no"], old["changed_by"][0]["en_banc"]), ("폐기", FULL[1], 1))
        self.assertEqual(old["changed_by"][0]["note"], "이 판결과 어긋나는 범위에서 폐기")

    def test_cited_by(self):
        r = self.db.cited_by(*OLD)
        self.assertEqual([x["case_no"] for x in r["items"]], ["2003다20, 2003다21", "2004헌마5"])       # 전합이 앞
        self.assertEqual((r["total"], r["hidden"], r["next"]), (2, 0, None))
        first = r["items"][0]
        self.assertEqual((first["said"], first["opinion"], first["times"], first["how"]), (f"{RULE} {EVIL}", "다수의견", 2, "폐기"))
        self.assertIsNone(r["items"][1]["said"])
        self.assertEqual([x["date"] for x in self.db.cited_by(*OLD, order="new")["items"]], ["2004-05-01", "2003-05-01"])
        one = self.db.cited_by(*OLD, limit=1)
        self.assertEqual((len(one["items"]), one["next"], self.db.cited_by(*OLD, start=1, limit=1)["items"][0]["case_no"]), (1, 1, "2004헌마5"))
        self.assertIsNone(self.db.cited_by("대법원", "없는 번호", "2001-01-01"))

    def test_joined_numbers_count_as_one_case(self):
        row = self.db.find_decision(*FULL)
        self.assertEqual(sorted(self.db._nos(row)), ["2003다20", "2003다21"])

    def test_hash_lines_inside_the_body_stay(self):
        body = "# 제목\n이어진 제목\n\n출처: https://www.law.go.kr/x\n\n【이유】\n앞 글\n# 밑줄 그은 부분은 바뀌었다.\n출처: https://example.com 을 본다.\n뒤 글"
        s = _split_body(body, [])
        self.assertEqual([p["text"] for x in s for p in x["paras"]],
                         ["이어진 제목", "앞 글", "# 밑줄 그은 부분은 바뀌었다.", "출처: https://example.com 을 본다.", "뒤 글"])
        nothing_lost(self, body, s)
        self.assertEqual([p["text"] for x in _split_body("【이유】\n# 첫 줄이다.", []) for p in x["paras"]], ["# 첫 줄이다."])
        with self.assertRaises(AssertionError):                               # 시험이 빠진 줄을 알아채는지
            s[1]["paras"].pop(1)
            nothing_lost(self, body, s)

    def test_body_without_headers(self):
        self.assertEqual(_split_body("", []), [])
        s = _split_body("제목 없는 글이다.\n둘째 줄.", [])
        self.assertEqual([(x["kind"], len(x["paras"])) for x in s], [("", 2)])


@needs_real
class Real(ServerCase):
    """판례를 사건번호로 불러 확인하므로 전부 넣은 색인을 쓴다. public-clean 쪽은 test_public.py."""
    @classmethod
    def setUpClass(cls):
        cls.index = full_index()

    def place(self, no):
        d = self.get("/api/search", q=no).json["decisions"][0]
        return {"court": d["court"], "no": d["case_no"], "date": d["date"]}

    def test_sampled_cases_keep_the_source(self):
        arc = sqlite3.connect(config.db_uri(config.ARCHIVE_DB, "mode=ro&immutable=1"), uri=True)
        self.addCleanup(arc.close)
        top = arc.execute("SELECT max(decision_id) FROM decisions").fetchone()[0]
        big = [r for (r,) in arc.execute("SELECT decision_id FROM decision_opinions GROUP BY 1 ORDER BY count(*) DESC LIMIT 25")]
        n = 0
        for i in big + random.Random(20261229).sample(range(1, top + 1), 400):
            r = arc.execute("SELECT court, case_no, decision_date, body FROM decisions WHERE decision_id=?", (i,)).fetchone()
            d = r and self.app.legal.decision(*r[:3])
            if not d or not r[3]:
                continue
            n += 1
            with self.subTest(r[1]):
                nothing_lost(self, r[3], d["sections"])
                for s in d["sections"]:
                    for p in s["paras"]:
                        spans_ok(self, p)
                for x in d["outline"]:
                    self.assertLess(x["p"], len(d["sections"][x["sec"]]["paras"]))
        self.assertGreater(n, 350)

    def test_hash_lines_of_two_real_cases(self):
        """R1 감사 B1. 빠졌던 세 줄(50, 156, 73자)이 강조 자리와 상관없이 그대로 온다. 두 판결이 없는 공개용 원본에서는 아래 시험이 같은 것을 본다."""
        arc = sqlite3.connect(config.db_uri(config.ARCHIVE_DB, "mode=ro&immutable=1"), uri=True)
        self.addCleanup(arc.close)
        total = want = 0
        for no, rows in (("2006두0125", {161: 50, 182: 156}), ("2006두17093", {52: 73})):
            if not has_prec() and not arc.execute("SELECT 1 FROM decision_case_nos WHERE case_no=?", (no,)).fetchone():
                continue
            want += sum(rows.values())
            p = self.place(no)
            body = arc.execute("SELECT body FROM decisions WHERE court=? AND case_no=? AND decision_date=?", tuple(p.values())).fetchone()[0]
            d = self.get("/api/decision", **p).json
            nothing_lost(self, body, d["sections"])
            texts = {x["text"]: x for s in d["sections"] for x in s["paras"]}
            for n, size in rows.items():
                line = body.split("\n")[n - 1].strip()
                self.assertEqual((line[:2], len(line)), ("# ", size))
                self.assertIn(line, texts)                                     # 강조를 끄면 보이는 글
                x, cuts = texts[line], {0, len(line)}
                for name in SPANS:
                    cuts |= {v for y in x.get(name, []) for v in (y["s"], y["e"])}
                at = sorted(cuts)
                self.assertEqual("".join(line[a:b] for a, b in zip(at, at[1:])), line)      # 강조를 켜서 잘라 그려도 같은 글
                total += len(line)
        self.assertEqual(total, want)
        if has_prec():
            self.assertEqual(total, 279)

    def test_hash_lines_put_into_real_cases(self):
        """어느 원본에나 있는 판례로 본다. 맨 앞의 '# 제목' 은 머리로 빠지고, 이유 속에 끼운 '# ' 줄은 글로 남는다."""
        arc = sqlite3.connect(config.db_uri(config.ARCHIVE_DB, "mode=ro&immutable=1"), uri=True)
        self.addCleanup(arc.close)
        line = "# 이 줄은 판결의 글이고 제목이 아니다"
        for no in ("2001도3495", "86스11", "2007헌바73", "2008도3090", "2011도9919"):
            with self.subTest(no):
                p = self.place(no)
                body = arc.execute("SELECT body FROM decisions WHERE court=? AND case_no=? AND decision_date=?", tuple(p.values())).fetchone()[0]
                self.assertTrue(body.startswith("# "))
                d = self.get("/api/decision", **p).json
                nothing_lost(self, body, d["sections"])
                self.assertFalse(any(x["text"].startswith("# ") for s in d["sections"] for x in s["paras"]))
                rows = body.split("\n")
                rows.insert(len(rows) * 2 // 3, line)
                sections = _split_body("\n".join(rows), [])
                nothing_lost(self, "\n".join(rows), sections)
                self.assertEqual(sum(x["text"].count(line) for s in sections for x in s["paras"]), 1)

    def cites(self, no, date=None):
        p = self.place(no)
        r = self.get("/api/cited-by", **(p if date is None else {**p, "no": date[0], "date": date[1]})).json
        return r, {x["case_no"]: x for x in r["items"]}

    def test_citing_case_is_found_by_its_id(self):
        """R1 감사 B2. '2017도16593-1' 처럼 번호 표에 없는 꼴도 빠지지 않는다."""
        r, got = self.cites("2011도9919")
        self.assertEqual((r["total"], r["hidden"], list(got)), (1, 0, ["2017도16593-1"]))
        self.assertEqual(self.get("/api/decision", **self.place("2011도9919")).json["cited_by"], {"total": 1, "hidden": 0, "earlier": 0})

    def test_every_edge_is_accounted_for(self):
        """대상 1,500건에서 원본의 인용 판례가 하나도 말없이 빠지지 않는지 센다."""
        db = self.app.legal
        with db._ix.get() as c, db._archive() as a:
            odd = [d for d in c.execute("SELECT * FROM decisions") if d["case_no"].split(",")[0].strip() not in db._nos(d) or "-" in d["case_no"]]
            nos = {n for d in odd for (n,) in a.execute("SELECT DISTINCT dst_case_no FROM citation_edges WHERE src_id=?", (d["src_id"],))}
            targets = {r["rid"]: r for n in nos for r in c.execute("SELECT d.* FROM case_nos k JOIN decisions d USING(rid) WHERE k.case_no=?", (n,))}
            self.assertGreater(len(targets), 50)
            top = c.execute("SELECT max(rid) FROM decisions").fetchone()[0]
            for i in random.Random(7).sample(range(1, top + 1), 1500):
                targets.setdefault(i, c.execute("SELECT * FROM decisions WHERE rid=?", (i,)).fetchone())
            for r in targets.values():
                ns = db._nos(r)
                if any(n in db._twins for n in ns):
                    continue
                src = {s for n in ns for (s,) in a.execute("SELECT DISTINCT src_id FROM citation_edges WHERE dst_case_no=?", (n,))} - {r["src_id"]}
                rows, hidden, early = db._citing(c, a, r)
                self.assertEqual(len(rows) + hidden + early, len(src), r["case_no"])
                self.assertEqual(hidden, sum(db._by_src(c, s)["unverified"] and db._by_src(c, s)["decided"] >= r["decided"] for s in src))
                self.assertTrue(all(d["decided"] >= r["decided"] and not maybe for d, maybe in rows))

    def test_shared_number_is_told_apart_by_date(self):
        r, got = self.cites("2001도3495", ("2001도3495", "2005-03-10"))
        self.assertEqual((set(got), r["total"], r["earlier"]), ({"2006도1955", "2008도7537"}, 2, 1))
        self.assertNotIn("2004헌가8", got)
        _, old = self.cites("2001도3495", ("2001초472,2001도3495", "2004-04-13"))
        self.assertIn("2004헌가8", old)
        self.assertNotIn("2006도1955", old)
        two = [d["date"] for d in self.get("/api/search", q="2008도3090").json["decisions"]]
        if has_prec() or "2008-08-21" in two:
            r, got = self.cites("2008도3090", ("2008도3090", "2008-08-21"))             # 글에 적힌 선고일이 다르면 다른 판결이다
            self.assertEqual(list(got), ["2023도3217"])
        else:                                                                          # 21일 판결이 없는 원본이면 11일 판결만 있고, 그것을 부르는 판결은 그대로다
            self.assertEqual(two, ["2008-08-11"])
            r, got = self.cites("2008도3090", ("2008도3090", "2008-08-11"))
            self.assertLessEqual({"2009도7070", "2010도10104"}, set(got))
        r, got = self.cites("86스11", ("86스11", "1987-09-29"))
        _, old = self.cites("86스11", ("86스11", "1986-07-04"))
        self.assertEqual([k for k in ("95스32",) if (k in got) != (k in old)], ["95스32"])     # 둘 가운데 적힌 날의 것 하나에만 붙는다
        r, got = self.cites("2006헌바113", ("2006헌바113", "2009-04-30"))                # 같은 날 둘이면 모호하다고 알린다
        self.assertEqual([(k, x["maybe"]) for k, x in got.items()], [("2022헌바73", True)])

    def test_shared_number_in_changes_and_links(self):
        get = lambda no, day: self.get("/api/decision", court="대법원", no=no, date=day).json
        right, other = get("88누7248", "1991-05-28"), get("88누7248", "1991-08-27")
        self.assertEqual((right["changed"], [x["case_no"] for x in right["changed_by"]]), ("변경", ["2008두150"]))
        self.assertEqual((other["changed"], other["changed_by"]), (None, []))
        self.assertEqual([(x["case_no"], x["date"], x["maybe"]) for x in get("2008두150", "2011-07-21")["changes"]], [("88누7248", "1991-05-28", False)])
        refs = [r for s in get("2006도1955", "2006-06-09")["sections"] for p in s["paras"] for r in p["refs"] if r.get("case_no") == "2001도3495"]
        self.assertTrue(refs)
        self.assertEqual({r["date"] for r in refs}, {"2005-03-10"})                     # 시트가 그 판결을 바로 연다
        late = [r for s in get("2008두150", "2011-07-21")["sections"] for p in s["paras"] for r in p["refs"] if r.get("case_no") == "88누7248"]
        self.assertEqual({(r["date"], r["changed"]) for r in late}, {("1991-05-28", "변경")})
        both = self.get("/api/search", q="2001도3495").json
        self.assertTrue(both["exact"] and len(both["decisions"]) == 2)                  # 날짜를 모르면 시트가 고르게 한다

    def test_quotes_are_verbatim(self):
        arc = sqlite3.connect(config.db_uri(config.ARCHIVE_DB, "mode=ro&immutable=1"), uri=True)
        self.addCleanup(arc.close)
        r = self.get("/api/cited-by", **self.place("95다28625")).json
        flat = lambda t: re.sub(r"\s+", "", t)
        self.assertTrue(any(x["said"] for x in r["items"]))
        for x in r["items"]:
            body = arc.execute("SELECT body FROM decisions WHERE court=? AND case_no=? AND decision_date=?", (x["court"], x["case_no"], x["date"])).fetchone()[0]
            if x["said"]:
                self.assertIn(flat(x["said"]), flat(body))

    def test_paging_reaches_every_citing_case(self):
        p = self.place("96헌마172")
        for order in ("weight", "new"):
            seen, start, dates = [], 0, []
            while start is not None:
                r = self.get("/api/cited-by", **p, order=order, start=start).json
                seen += [(x["court"], x["case_no"], x["date"]) for x in r["items"]]
                dates += [x["date"] for x in r["items"]]
                start = r["next"]
            self.assertEqual((len(seen), len(set(seen))), (r["total"], r["total"]))
            self.assertGreater(r["total"], 100)
        self.assertEqual(dates, sorted(dates, reverse=True))

    def test_changed_case_points_to_the_newer_one(self):
        d = self.get("/api/decision", **self.place("2007다27670")).json
        self.assertEqual((d["changed"], [x["case_no"] for x in d["changed_by"]]), ("변경", ["2018다248626"]))
        new = self.get("/api/decision", **self.place("2018다248626")).json
        self.assertIn("2007다27670", [x["case_no"] for x in new["changes"]])
        self.assertEqual(sum(s["kind"] == "opinion" for s in new["sections"]), 4)

    def test_bad_values(self):
        p = self.place("95다28625")
        for more in ({"order": "x"}, {"start": -1}, {"start": "a"}):
            self.assertEqual(self.get("/api/cited-by", **p, **more).status, 400)
        self.assertEqual(self.get("/api/cited-by", court="대법원", no="' OR 1=1 --", date="2000-01-01").status, 404)

    def test_giant_cases_open_in_time(self):
        slow = {}
        for no in ("2013헌다1", "2016도10912", "96헌마172", "91헌마111", "95다28625"):
            p = self.place(no)
            for path in ("/api/decision", "/api/cited-by"):
                ms = []
                for _ in range(5):
                    t = time.perf_counter()
                    r = self.get(path, **p)
                    ms.append((time.perf_counter() - t) * 1000)
                    self.assertEqual(r.status, 200)
                slow[f"{no} {path}"] = round(sorted(ms)[2], 1)
        print("\n  큰 판례(다섯 번의 가운데 값, ms):", json.dumps(slow, ensure_ascii=False))
        self.assertLess(max(slow.values()), 100)                          # 목표는 50. 바쁜 기기에서 시험이 흔들리지 않게 넉넉히 본다

    def test_reading_place(self):
        p = self.place("2018다248626")
        ref = f"p:{p['court']}:{p['no']}:{p['date']}"
        self.assertIsNone(self.get("/api/decision", **p).json["mine"]["reading"])
        self.ok("PUT", "/api/reading", {"ref": ref, "sec": 8, "para": 12, "quote": "가. 글머리"})
        self.ok("PUT", "/api/reading", {"ref": ref, "sec": 8, "para": 20, "quote": "나. 글머리"})
        got = self.get("/api/decision", **p).json["mine"]["reading"]
        self.assertEqual((got["sec"], got["para"], got["quote"]), (8, 20, "나. 글머리"))
        self.assertTrue(self.ok("DELETE", "/api/reading", {"ref": ref})["removed"])
        self.assertFalse(self.ok("DELETE", "/api/reading", {"ref": ref})["removed"])
        for bad in ({"sec": -1}, {"para": 5000}, {"quote": ""}, {"quote": "가" * 81}, {"quote": 3}, {"sec": "x"}, {"ref": "a:민법:10700"}):
            self.assertEqual(self.call("PUT", "/api/reading", {"ref": ref, "sec": 0, "para": 0, "quote": "글", **bad}).status, 400, bad)
        self.assertEqual(self.call("PUT", "/api/reading", {"ref": "p:대법원:1전1:2000-01-01", "sec": 0, "para": 0, "quote": "글"}).status, 404)
        self.assertEqual(self.call("PUT", "/api/reading", {"ref": ref}, headers={**JSON_HEAD, "Origin": "https://evil.example"}).status, 403)

    def test_longest_case_number_and_article_zero(self):
        ix = sqlite3.connect(config.db_uri(self.index, "mode=ro"), uri=True)
        self.addCleanup(ix.close)
        court, no, day = ix.execute("SELECT court, case_no, decided FROM decisions ORDER BY length(case_no) DESC LIMIT 1").fetchone()
        self.assertGreater(len(no), 120)
        self.assertEqual(self.get("/api/decision", court=court, no=no, date=day).json["case_no"], no)
        self.assertTrue(self.ok("PUT", "/api/bookmark", {"ref": f"p:{court}:{no}:{day}", "on": True})["bookmarked"])
        law = ix.execute("SELECT l.name FROM articles a JOIN laws l USING(law_id) WHERE a.sort=0 LIMIT 1").fetchone()[0]
        self.assertEqual(self.get("/api/article", law=law, sort=0).status, 200)
        self.assertTrue(self.ok("PUT", "/api/bookmark", {"ref": f"a:{law}:0", "on": True})["bookmarked"])
        self.assertEqual({x["target"]["gone"] for x in self.get("/api/mine").json["bookmarks"]}, {False})

    def test_two_content_lengths_are_refused(self):
        import socket
        with socket.create_connection(("127.0.0.1", self.port), 5) as s:
            s.sendall(f"PUT /api/bookmark HTTP/1.1\r\nHost: {self.host}\r\nX-Requested-With: oyer-lex\r\nContent-Type: application/json\r\n"
                      "Content-Length: 2\r\nContent-Length: 40\r\n\r\n{}".encode())
            self.assertIn(b" 411 ", s.recv(200))


class Offsets(unittest.TestCase):
    """자리는 브라우저가 세는 UTF-16 단위로 나간다."""
    @staticmethod
    def js_slice(text, s, e):
        return text.encode("utf-16-le")[2 * s:2 * e].decode("utf-16-le")

    def test_wide_characters_do_not_shift(self):
        for lead in ("𠀀", "⚖️", "𠀀와 ⚖️와 𡈽"):
            text = f"{lead} 이는 민법 제3조와 2001다10 판결에 따른다. 다만, 이를 취소할 수 없다."
            with self.subTest(lead):
                found = find_cases(text)
                to_utf16(text, found)
                self.assertEqual([self.js_slice(text, x["s"], x["e"]) for x in found], ["2001다10"])
                n = text.index("다만")
                self.assertEqual(self.js_slice(text, utf16_at(text, n), utf16_at(text, n + 2)), "다만")
        self.assertEqual((utf16_at("가𠀀나", 1), utf16_at("가𠀀나", 2), utf16_at("가⚖️나", 3)), (1, 3, 3))
        self.assertEqual((cut_utf16("가𠀀나", 3, 4), cut_utf16("가𠀀나", 2, 3), cut_utf16("가나", 1, 2)), ("나", "", "나"))
        self.assertEqual(reanchor([{"para": 0, "s": 0, "e": 2, "quote": "취소"}], [{"text": "𠀀 취소"}])[0]["s"], 3)

    def dressed(self, db, body):
        with db._ix.get() as c:
            return db._body(c, body, set(), "2020-01-01", [])["sections"]

    @needs_real
    def test_real_cases_with_wide_characters(self):
        db = LegalDB(full_index())
        self.addCleanup(db.close)
        with db._archive() as a:
            rows = a.execute("SELECT court, case_no, decision_date FROM decisions WHERE body GLOB ?", (f"*[{chr(0x10000)}-{chr(0x10FFFF)}]*",)).fetchall()
            some = [a.execute("SELECT body FROM decisions WHERE case_no=?", (no,)).fetchone()[0] for no in ("2001도3495", "2007헌바73", "2011도9919")]
        if has_prec():
            self.assertEqual(len(rows), 13)
        # 원본에 그런 판례가 몇 건이든, 진짜 판례에 넓은 글자를 끼운 글로도 같은 것을 본다
        made = [re.sub(r"(?m)^(?=[가-힣\d(])", "𠀀 ", b) for b in some]
        seen = [db.decision(*r)["sections"] for r in rows] + [self.dressed(db, b) for b in made]
        n = 0
        for sections in seen:
            for s in sections:
                for p in s["paras"]:
                    for x in p["refs"]:
                        word = self.js_slice(p["text"], x["s"], x["e"])
                        self.assertRegex(word, r"^\S.*[\d조항호)]$" if x["type"] == "article" else r"^\d{2,4}\s?[가-힣]+\s?\d+$")
                    for x in p.get("signs", []):
                        word = self.js_slice(p["text"], x["s"], x["e"])
                        self.assertEqual(word, word.strip())
                        self.assertRegex(word, r"^[가-힣]")
                    n += any(ord(ch) > 0xFFFF for ch in p["text"])
        self.assertGreaterEqual(n, len(rows) + 30)

    def test_dates_beside_a_number(self):
        for text, want in (("대법원 2005. 3. 10. 선고 2001도3495 판결", {"2005-03-10"}), ("1991.5.28. 선고 2001도3495", {"1991-05-28"}),
                           ("대법원 2001. 1. 1. 선고 99다1 판결, 2001도3495 판결", set()), ("소송계속중(2001도3495)", set()), ("2005. 3. 10. 선고 2001도34951 판결", set())):
            with self.subTest(text):
                self.assertEqual(quoted_dates(text, "2001도3495"), want)


class OldRecords(unittest.TestCase):
    """v1 이 만든 기록 DB 를 그대로 연다."""
    V1 = """
    CREATE TABLE highlights(id INTEGER PRIMARY KEY AUTOINCREMENT, ref TEXT NOT NULL, para INTEGER NOT NULL, s INTEGER NOT NULL, e INTEGER NOT NULL,
      whole INTEGER NOT NULL DEFAULT 0, kind TEXT NOT NULL CHECK(kind IN ('요건','효과','예외','함정')), quote TEXT NOT NULL, created_at TEXT NOT NULL, UNIQUE(ref, para, s, e));
    CREATE TABLE notes(ref TEXT PRIMARY KEY, body TEXT NOT NULL, updated_at TEXT NOT NULL) WITHOUT ROWID;
    CREATE TABLE bookmarks(ref TEXT PRIMARY KEY, created_at TEXT NOT NULL) WITHOUT ROWID;
    CREATE TABLE review_items(ref TEXT PRIMARY KEY, reason TEXT NOT NULL CHECK(reason IN ('주의','오답')), cue TEXT NOT NULL DEFAULT '', added_at TEXT NOT NULL,
      due_on TEXT NOT NULL, interval_days INTEGER NOT NULL DEFAULT 1, growth REAL NOT NULL DEFAULT 2.2, reps INTEGER NOT NULL DEFAULT 0,
      lapses INTEGER NOT NULL DEFAULT 0, last_day TEXT, paused INTEGER NOT NULL DEFAULT 0) WITHOUT ROWID;
    CREATE TABLE review_log(id INTEGER PRIMARY KEY AUTOINCREMENT, ref TEXT NOT NULL, grade TEXT NOT NULL, day TEXT NOT NULL, at TEXT NOT NULL, before TEXT NOT NULL);
    CREATE TABLE history(ref TEXT PRIMARY KEY, at TEXT NOT NULL) WITHOUT ROWID;
    INSERT INTO highlights(ref,para,s,e,kind,quote,created_at) VALUES('a:민법:10700',0,0,5,'요건','의사표시는','2026-12-01');
    INSERT INTO notes VALUES('a:민법:10700','예전 메모','2026-12-01');
    INSERT INTO bookmarks VALUES('p:대법원:2000다38718:2001-05-08','2026-12-01');
    INSERT INTO review_items(ref,reason,added_at,due_on) VALUES('a:민법:10700','주의','2026-12-01','2026-12-02');
    INSERT INTO history VALUES('a:민법:10700','2026-12-01');
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="oyer-lex-")
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "s.sqlite"

    def rows(self, con):
        return {t: con.execute(f"SELECT * FROM {t}").fetchall() for t in ("highlights", "notes", "bookmarks", "review_items", "history")}

    def test_v1_file_opens_with_nothing_lost(self):
        con = sqlite3.connect(self.path)
        con.executescript(self.V1)
        before = self.rows(con)
        con.close()
        if os.name == "posix":
            os.chmod(self.path, 0o644)
        for _ in range(2):                                                    # 두 번 열어도 같다
            db = StudyDB(self.path, today=lambda: date(2026, 12, 29))
            self.assertEqual(db.mine("a:민법:10700")["note"]["body"], "예전 메모")
            db.put_reading(P, 3, 4, "글머리")
            db.close()
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        con = sqlite3.connect(self.path)
        self.addCleanup(con.close)
        self.assertEqual(self.rows(con), before)
        # v1 코드가 다시 열어도 새 표는 모르는 표일 뿐이다
        self.assertEqual(con.execute("SELECT count(*) FROM reading").fetchone()[0], 1)

    def test_reading_keeps_a_limit(self):
        db = StudyDB(self.path)
        self.addCleanup(db.close)
        for n in range(1, 304):
            db.put_reading(f"p:대법원:2000다{n}:2001-01-01", 0, n, "글")
        self.assertEqual(db._one("SELECT count(*) n FROM reading")["n"], 300)
        with self.assertRaises(StudyError):
            db.put_reading("a:민법:10700", 0, 0, "글")

    def test_undo_does_not_touch_a_re_added_item(self):
        db = StudyDB(self.path, today=lambda: date(2026, 12, 29))
        self.addCleanup(db.close)
        db.add_review("a:민법:10700")
        log = db.grade("a:민법:10700", "sure")["log_id"]
        db.remove_review("a:민법:10700")
        self.assertFalse(db.undo(log))
        time.sleep(0.003)
        db.add_review("a:민법:10700")
        before = db.review_items()
        self.assertFalse(db.undo(log))
        self.assertEqual(db.review_items(), before)

    def test_reanchor_only_when_unique_everywhere(self):
        h = [{"para": 5, "s": 0, "e": 1, "quote": "가"}]
        self.assertTrue(reanchor(h, [{"text": "나가가"}, {"text": "다가"}])[0]["lost"])
        self.assertTrue(reanchor([{**h[0], "quote": "가가"}], [{"text": "가가가"}])[0]["lost"])         # 겹쳐 나오는 것도 둘이다
        self.assertEqual(reanchor(h, [{"text": "나"}, {"text": "다가"}])[0]["para"], 1)

    def test_ref_limits(self):
        self.assertEqual(parse_ref("a:법관윤리강령:0")["sort"], 0)
        self.assertEqual(len(parse_ref("p:대법원:" + "9" * 144 + ":2001-01-01")["case_no"]), 144)
        with self.assertRaises(StudyError):
            parse_ref("p:대법원:" + "9" * 201 + ":2001-01-01")

    def test_branch_number_over_99(self):
        names = LawNames.build(["민법"])
        q = parse_query("민107의100", names)
        self.assertNotEqual((q.kind, q.sort), ("article", 10800))
        self.assertEqual(parse_query("민107의99", names).sort, 10799)
        self.assertEqual(find_refs("민법 제107조의100을 본다", names, None), [])
        self.assertIsNone(build_index._sort_of("제107조의100"))
        self.assertEqual(build_index._sort_of("제107조의99"), 10799)
        self.assertEqual(build_index._sort_of("전문"), 1)


if __name__ == "__main__":
    unittest.main()
