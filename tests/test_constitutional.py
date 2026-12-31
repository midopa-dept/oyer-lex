"""위헌·헌법불합치 표시와 헌법재판소의 판례 변경. 앞은 지어낸 표와 작은 DB, 뒤의 Real 은 공개한 색인과 원본으로 본다."""
import hashlib
import json
import re
import sqlite3
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path
from unittest import mock

from support import HAVE_REAL, TODAY, LegalDB, ServerCase, build_index, config, make_archive
import constitutional

COURT = constitutional.COURT
BODY = "제5조(벌칙) 금지한 것을 한 사람은 벌금에 처한다."
TABLE = f"""
헌법불합치 | 2019헌바4, 2019헌가5 | 2019-05-01 | 2027-06-30
민법 5 {constitutional.digest(BODY)} ; 민법 6 {constitutional.digest("제6조(다른 것) 여섯째 글이다.")}
민법 제5조 중 ‘벌금’에 관한 부분은 헌법에 합치되지 아니한다.

위헌 | 2020헌가7 | 2020-05-01 | -
민법 7의2 {constitutional.digest("제7조의2(옛 글) 결정 때의 글이다.")}
민법 제7조의2는 헌법에 위반된다.
* 덧붙이는 말이다.
"""
TURNS = """
2019헌바4 | 2019-05-01 | 2004헌마5, 2010헌마77
종전의 2004헌마5 결정은 이 결정과 저촉되는 범위에서 변경한다.
"""


class Table(unittest.TestCase):
    def test_the_real_table_is_well_formed(self):
        self.assertEqual((len(constitutional.REVIEWS), sum(map(len, constitutional.REVIEWS.values()))), (46, 48))
        self.assertEqual((len(constitutional.REVERSES), len(constitutional.REVERSED)), (20, 40))
        for (law, sort), marks in constitutional.REVIEWS.items():
            self.assertTrue(sort >= 100 and law == law.strip())
            for x in marks:
                self.assertIn(x["kind"], ("위헌", "헌법불합치", "한정위헌", "입법부작위"))
                for day in (x["date"], x["until"] or x["date"]):
                    self.assertRegex(day, r"^(19|20)\d\d-[01]\d-[0-3]\d$")
                self.assertTrue(all(re.fullmatch(r"\d{2,4}헌[가-사]\d+", no) for no in x["cases"]))
                self.assertTrue(x["digests"] and all(re.fullmatch(r"[0-9a-f]{12}", d) for d in x["digests"]))
                self.assertTrue(x["note"].endswith(".") and x["date"] <= constitutional.AS_OF)
                self.assertNotRegex(x["note"], r"법률 제\d+호")
        for old, by in constitutional.REVERSED.items():
            for x in by:
                self.assertIn(old, x["note"])
                self.assertRegex(x["note"], "변경")
                self.assertGreaterEqual(int(x["date"][:4]), 1900 + int(old[:2]) if len(old.split("헌")[0]) == 2 else int(old[:4]))
        self.assertEqual(len(constitutional.names()), 46)
        self.assertIn("형법 제269조", constitutional.names())

    def test_words_follow_the_date(self):
        """시한 앞, 시한 날, 시한 뒤의 말이 다르다. 결정이 나기 전으로 물으면 표시가 없다."""
        with mock.patch.object(constitutional, "REVIEWS", constitutional._read_reviews(TABLE)):
            ask = lambda today, body=BODY: constitutional.reviews("민법", 500, body, today)  # noqa: E731
            self.assertEqual(ask("2019-04-30"), [])
            for today in ("2019-05-01", "2027-06-30"):
                self.assertEqual(ask(today)[0]["says"], "헌법에 맞지 않지만, 고칠 때까지 2027. 6. 30.을 시한으로 계속 적용됩니다.")
            self.assertIn("시한(2027. 6. 30.)이 지났고", ask("2027-07-01")[0]["says"])
            self.assertEqual(constitutional.badge("민법", 500, BODY, TODAY), "헌법불합치")
            self.assertEqual(ask(TODAY, "제5조 삭제 <2024.1.1>"), [])
            self.assertEqual(constitutional.reviews("상법", 500, BODY, TODAY), [])

    def test_a_changed_text_is_not_called_unconstitutional(self):
        with mock.patch.object(constitutional, "REVIEWS", constitutional._read_reviews(TABLE)):
            x, = constitutional.reviews("민법", 500, BODY.replace("벌금", "과태료"), TODAY)
            self.assertEqual((x["same"], x["label"]), (False, "결정 뒤 글이 바뀜"))
            self.assertIn("개정 이력과 원문에서 확인", x["says"])
            self.assertIsNone(constitutional.badge("민법", 500, BODY.replace("벌금", "과태료"), TODAY))
            self.assertTrue(constitutional.reviews("민법", 500, BODY + " <개정 2020.1.1>", TODAY)[0]["same"])       # 날짜 표시와 빈칸만 다르다


def small(folder: Path) -> tuple[Path, Path]:
    archive, index = folder / "a.db", folder / "ix.sqlite"
    make_archive(archive)
    db = sqlite3.connect(archive)
    db.executemany("INSERT INTO statute_versions VALUES(1,?,?,?,?,'9','일부개정',?,NULL)", [
        ("제5조", 500, "벌칙", BODY, "2010-01-01"), ("제6조", 600, "다른 것", "제6조(다른 것) 여섯째 글이다.", "2010-01-01"),
        ("제7조의2", 702, "새 글", "제7조의2(새 글) 결정 뒤에 고친 글이다.", "2021-01-01")])
    rows = [(51, "2019헌바4, 2019헌가5(병합)", "벌칙 위헌소원", "2019-05-01", "헌법불합치", "벌금의 위헌 여부"), (52, "2020헌가7", "다른 사건", "2020-05-01", "위헌", "다른 위헌 여부"),
            (53, "2004헌마5", "번호가 같은 뒤의 사건", "2024-05-01", "기각", "뒤의 사건")]
    db.executemany("INSERT INTO decisions(decision_id,court,case_no,case_name,decision_date,disposition,issues,body,decision_type,is_en_banc,in_gazette,source_url,raw_sha256) "
                   "VALUES(?,'헌법재판소',?,?,?,?,?,'【이 유】 종전의 2004헌마5 결정은 이 결정과 저촉되는 범위에서 변경한다.','결정',0,0,'https://www.law.go.kr/q','s1')", rows)
    db.executemany("INSERT INTO decision_case_nos VALUES(?,?)", [("2019헌바4", 51), ("2019헌가5", 51), ("2020헌가7", 52), ("2004헌마5", 53)])
    db.commit()
    db.close()
    build_index.build(archive, index, TODAY, say=lambda *_: None)
    return archive, index


class Screen(ServerCase):
    """서버의 답. 색인과 원본 파일은 그대로 두고 읽을 때만 붙는다."""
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

    def test_the_article_says_so_everywhere(self):
        a = self.get("/api/article", law="민법", sort=500).json
        x, = a["reviews"]
        self.assertEqual((x["label"], x["cases"], x["until"]), ("헌법불합치 결정", ["2019헌바4", "2019헌가5"], "2027-06-30"))
        self.assertEqual(x["decision"]["date"], "2019-05-01")
        self.assertEqual(self.get("/api/decision", court=COURT, no=x["decision"]["case_no"], date="2019-05-01").status, 200)      # 표시에서 결정이 열린다
        self.assertEqual(self.get("/api/search", q="민법 5").json["direct"]["reviews"], a["reviews"])
        self.assertEqual({r["sort"]: r["review"] for r in self.get("/api/search", q="벌금").json["articles"]}, {500: "헌법불합치"})
        self.assertEqual({i["sort"]: [r["kind"] for r in i["reviews"]] for i in self.get("/api/law/%EB%AF%BC%EB%B2%95/stream", limit=20).json["items"] if i["reviews"]},
                         {500: ["헌법불합치"], 600: ["헌법불합치"], 702: ["위헌"]})
        self.assertEqual({i["sort"]: i["review"] for i in self.get("/api/law", name="민법").json["items"] if "review" in i}, {500: "헌법불합치", 600: "헌법불합치"})
        self.assertEqual(self.get("/api/article", law="민법", sort=300).json["reviews"], [])
        later = self.get("/api/article", law="민법", sort=702).json["reviews"][0]
        self.assertEqual((later["same"], later["aside"]), (False, "덧붙이는 말이다."))

    def test_the_old_decision_is_marked_and_the_new_one_lists_it(self):
        old = self.get("/api/decision", court=COURT, no="2004헌마5", date="2004-05-01").json
        self.assertEqual([(x["case_no"].split(",")[0], x["how"]) for x in old["changed_by"]], [("2019헌바4", "변경")])
        self.assertIn("저촉되는 범위에서 변경", old["changed_by"][0]["note"])
        marks = {d["date"]: d["changed"] for d in self.get("/api/search", q="2004헌마5").json["decisions"]}
        self.assertEqual(marks, {"2004-05-01": "변경", "2024-05-01": None})                        # 번호가 같아도 뒤에 난 결정은 아니다
        new = self.get("/api/decision", court=COURT, no="2019헌바4, 2019헌가5(병합)", date="2019-05-01").json
        self.assertEqual([(x["case_no"], x["how"], "court" in x) for x in new["changes"]], [("2004헌마5", "변경", True), ("2010헌마77", "변경", False)])

    def test_files_are_not_written(self):
        before = [hashlib.sha256(p.read_bytes()).hexdigest() for p in (self.index, self.archive)]
        self.get("/api/article", law="민법", sort=500)
        self.assertEqual([hashlib.sha256(p.read_bytes()).hexdigest() for p in (self.index, self.archive)], before)

    def test_a_new_table_makes_browsers_ask_again(self):
        """색인이 그대로여도 표나 판이 바뀌면 화면이 간직한 옛 답을 버린다."""
        seen = self.app.legal.epoch()
        for target, name in ((constitutional, "AS_OF"), (config, "VERSION")):
            with mock.patch.object(target, name, "2099-01-01"):
                self.assertNotEqual(self.app.legal.epoch(), seen)


@unittest.skipUnless(HAVE_REAL and config.INDEX_DB.stat().st_size == 704_380_928, "공개한 색인과 원본이 없다")
class Real(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = LegalDB(today=lambda: constitutional.AS_OF)
        cls.addClassCleanup(cls.db.close)
        cls.con = sqlite3.connect(config.db_uri(config.ARCHIVE_DB, "mode=ro&immutable=1"), uri=True)
        cls.addClassCleanup(cls.con.close)

    def test_the_articles_the_audit_named(self):
        for law, sort, kind, no, date, until, says in (
                ("형법", 26900, "헌법불합치", "2017헌바127", "2019-04-11", "2020-12-31", "시한(2020. 12. 31.)이 지났고"),
                ("형법", 27000, "헌법불합치", "2017헌바127", "2019-04-11", "2020-12-31", "시한(2020. 12. 31.)이 지났고"),
                ("민법", 81500, "헌법불합치", "2018헌바115", "2022-10-27", "2024-12-31", "시한(2024. 12. 31.)이 지났고"),
                ("민법", 99900, "위헌", "2021헌마1588", "2024-06-27", None, "효력이 없습니다"),
                ("공직선거법", 18900, "위헌", "2020헌마956", "2026-01-29", None, "효력이 없습니다")):
            with self.subTest(f"{law} {sort}"):
                x = next(x for x in self.db.article(law, sort)["reviews"] if x["case_no"] == no)
                self.assertEqual((x["kind"], x["date"], x["until"], x["same"]), (kind, date, until, True))
                self.assertIn(says, x["says"])
                self.assertEqual((x["decision"]["court"], x["decision"]["date"]), (COURT, date))
                self.assertEqual({i["sort"]: i.get("review") for i in self.db.law_toc(law)["items"]}[sort], kind)
        self.assertIn("제815조 제2호", self.db.article("민법", 81500)["reviews"][0]["note"])
        self.assertIn("제189조 제1항", self.db.article("공직선거법", 18900)["reviews"][0]["note"])
        self.assertEqual([(a["sort"], a["review"]) for a in self.db.search("낙태")["articles"][:2]], [(26900, "헌법불합치"), (27000, "헌법불합치")])

    def test_every_mark_fits_the_text_in_the_index(self):
        opened = 0
        for law, sort in constitutional.REVIEWS:
            a = self.db.article(law, sort)
            self.assertFalse(a["not_yet"] or a["deleted"], (law, sort))
            for x in a["reviews"]:
                self.assertTrue(x["same"], (law, sort, x["case_no"]))
                opened += bool(x["decision"])
        self.assertEqual(sum(map(len, constitutional.REVIEWS.values())), 48)
        self.assertGreaterEqual(opened, 44)

    def test_the_table_is_what_the_official_notes_say(self):
        """원본에 든 국가법령정보센터의 글에서 표를 다시 뽑아 맞댄다. 빠진 것도 남는 것도 없어야 한다."""
        note = re.compile(r"\[[^\[\]]*(?:위헌|헌법\s*불합치|헌법에)[^\[\]]*\]")
        docs: dict[str, dict[int, list[str]]] = {}
        for sha, z in self.con.execute("SELECT r.raw_sha256, r.raw_zlib FROM raw_documents r JOIN sources s USING(source_id) WHERE s.code LIKE '%law'"):
            raw = zlib.decompress(z)
            if "조문참고자료".encode() not in raw or not note.search(text := raw.decode("utf-8", "replace")):
                continue
            try:
                root = ET.fromstring(text)
            except ET.ParseError:
                continue
            for u in root.iter("조문단위"):
                got = [m[0] for v in u.iter("조문참고자료") for m in note.finditer(re.sub(r"\s+", " ", v.text or ""))]
                if got:
                    docs.setdefault(sha, {}).setdefault(int(u.findtext("조문번호")) * 100 + int(u.findtext("조문가지번호") or 0), []).extend(got)
        self.assertGreater(len(docs), 500)
        # 참고 글은 조문이 처음 생긴 판이 아니라 오늘 시행 중인 판의 원문에서 읽는다. 결정은 조문이 생긴 뒤에 나온다
        today = dict(self.con.execute("SELECT s.name, e.raw_sha256 FROM statute_editions e JOIN statutes s USING(statute_id) WHERE e.effective_from = "
                                      "(SELECT max(effective_from) FROM statute_editions WHERE statute_id = e.statute_id AND effective_from <= ?)", (constitutional.AS_OF,)))
        self.assertGreater(len(today), 3000)
        notes = {}
        for law, sort, sha, start in self.con.execute("SELECT s.name, v.sort, v.raw_sha256, v.effective_from FROM statute_versions v JOIN statutes s USING(statute_id)"):
            if sort in docs.get(sha := today.get(law, sha), ()) and law in self.db.laws:
                notes[law, sort, start] = docs[sha][sort]
        settled = re.compile(r"(?:개정|삭제|신설|반영)\s*함|해소됨|자동 효력 상실")       # 결정 뒤에 고쳤거나, 그 항이 이미 없다고 적힌 조문
        live = {}
        for (law, sort, start), found in notes.items():
            a = self.db.article(law, sort, brief=True)
            done = " ".join(x for x in found if settled.search(x))
            still = [x for x in found if not settled.search(x) and not any(d in done for d in re.findall(r"(?:19|20)\d\d\.\d+\.\d+", x.split("법률")[0]))]
            if a and not a["not_yet"] and a["effective_from"] == start and still:
                live[law, sort] = still
        # 고친 말이 참고 글에 바로 이어져 있지 않은 하나는 글로 확인하고 뺐다
        self.assertIn("1997.3.13", live.pop(("노동조합 및 노동관계조정법", 9400))[0])       # 결정은 1997년의 글, 지금 글에는 2020년에 더한 단서가 있다
        self.assertIn("상당한 주의와 감독을 게을리하지 아니한 경우에는", self.db.article("노동조합 및 노동관계조정법", 9400)["paras"][0]["text"])
        self.assertEqual(set(live), set(constitutional.REVIEWS))
        flat = lambda s: re.sub(r"\((?:제정|개정)?\s*(?:19|20)\d\d\.\s*\d+\.\s*\d+\.?\s*법률\s*제\d+호[^()]*\)|[\s,.\[\]]", "", s)  # noqa: E731
        for key, marks in constitutional.REVIEWS.items():
            for x in marks:
                self.assertTrue(any(flat(x["note"]) in flat(n) and x["cases"][0] in n for n in live[key]), (key, x["cases"]))

    def test_overruled_decisions_are_marked(self):
        named = "94헌가4 95헌바19 90헌마110 2004헌바4 91헌바14 2002헌마699 99헌마663 2009헌라3 2004헌바9 2013헌마805 2011헌바163 2017헌가2 2010헌바402".split()
        self.assertLessEqual(set(named), set(constitutional.REVERSED))
        for old, by in constitutional.REVERSED.items():
            with self.subTest(old):
                hits = [d for d in self.db.search(old)["decisions"] if d["court"] == COURT]
                self.assertTrue(hits and hits[0]["changed"], hits)
                d = self.db.decision(COURT, hits[0]["case_no"], hits[0]["date"])
                self.assertLessEqual({x["case_no"] for x in by}, {n for x in d["changed_by"] for n in re.findall(r"\d{2,4}헌[가-사]\d+", x["case_no"])} | {x["case_no"] for x in by if any(
                    x["date"] == y["date"] for y in d["changed_by"])})

    def test_the_quoted_sentence_is_in_the_newer_decision(self):
        flat = lambda s: re.sub(r"\s+", "", s)  # noqa: E731
        for new, olds in constitutional.REVERSES.items():
            with self.subTest(new):
                x = constitutional.REVERSED[olds[0]]
                x = next(y for y in x if y["case_no"] == new)
                body = self.con.execute("SELECT d.body FROM decisions d JOIN decision_case_nos n USING(decision_id) WHERE n.case_no=? AND d.court=? AND d.decision_date=?",
                                        (new, COURT, x["date"])).fetchone()[0]
                self.assertIn(flat(x["note"]), flat(body))

    def test_the_abortion_decisions_point_at_each_other(self):
        old = self.db.decision(COURT, "2010헌바402", "2012-08-23")
        self.assertEqual([(x["case_no"], x["how"]) for x in old["changed_by"]], [("2017헌바127", "변경")])
        self.assertIn("2010헌바402", [x["case_no"] for x in self.db.decision(COURT, "2017헌바127", "2019-04-11")["changes"]])
        linked = {x["case_no"]: x["changed"] for x in self.db.linked("형법", 27000)["items"]}
        self.assertEqual((linked["2010헌바402"], linked["2017헌바127"]), ("변경", None))

    def test_the_answers_can_be_sent(self):
        json.dumps([self.db.article(law, sort) for law, sort in constitutional.REVIEWS], ensure_ascii=False)


if __name__ == "__main__":
    unittest.main()
