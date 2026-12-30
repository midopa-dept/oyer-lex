"""앞으로 시행될 조문. 글이 그대로인 판에는 '부터 바뀌는 조문' 을 띄우지 않고, 앞날의 판만 있는 조문을 새 조문이라고 단정하지 않는다."""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from support import HAVE_REAL, TODAY, LegalDB, build_index, config, make_archive
from legal_db import real_changes, same_text


def row(body, title="보기", start="2027-01-01"):
    return {"title": title, "body": body, "effective_from": start}


class Rules(unittest.TestCase):
    def test_same_text_ignores_only_spaces_and_dated_marks(self):
        a = row("제1조(보기) 하나.\n② 둘. <개정 2020.1.1>")
        for body in ("제1조(보기)  하나. ②둘.", "제1조(보기) 하나.\n② 둘. <개정 2020.1.1, 2027.1.1>", "제1조(보기) 하나.\r\n② 둘. <신설 2027. 1. 1.>"):
            self.assertTrue(same_text(a, row(body)), body)
        for other in (row("제1조(보기) 하나.\n② 셋."), row(a["body"], title="다른 제목"), row("제1조(보기) 하나.\n② 둘. <별표 1>"), row("제1조 삭제 <2027.1.1>")):
            self.assertFalse(same_text(a, other), other)
        self.assertTrue(same_text(row("가", title=None), row("가", title="")))
        self.assertTrue(same_text(row("\u1100\u1161"), row("가")))                       # 풀어 쓴 글자

    def test_each_version_is_compared_with_the_one_just_before_it(self):
        a, b = "제1조 하나.", "제1조 둘."
        pick = lambda now, *later: [int(r["effective_from"]) for r in real_changes(now and row(now), [row(x, start=str(i)) for i, x in enumerate(later)])]  # noqa: E731
        self.assertEqual(pick(a), [])
        self.assertEqual(pick(a, a, a), [])
        self.assertEqual(pick(a, b), [0])
        self.assertEqual(pick(a, a, b), [1])
        self.assertEqual(pick(a, b, b), [0])
        self.assertEqual(pick(a, b, a), [0, 1])                                       # 되돌아가는 것도 바뀌는 것이다
        self.assertEqual(pick(None, a, a, b), [0, 2])                                  # 지금 글이 없으면 첫 판이 시작이다


class Small(unittest.TestCase):
    """법의 다른 조문만 고쳐도 모든 조문이 그 시행일로 다시 온다. 원본과 같은 꼴로 만든다."""

    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory(prefix="oyer-lex-")
        cls.addClassCleanup(tmp.cleanup)
        cls.archive, cls.index = Path(tmp.name) / "a.db", Path(tmp.name) / "ix.sqlite"
        make_archive(cls.archive)
        db = sqlite3.connect(cls.archive)
        db.executemany("INSERT INTO statutes VALUES(?,?,'법률',NULL)", [(41, "앞법"), (42, "늦은법")])
        same, turn = "제{}조(보기) 그대로인 글이다.", "제{}조(보기) 바뀐 글이다. <개정 2028.3.1>"
        days = ("2011-07-20", "2026-10-02", "2028-03-01", "2029-01-01", None)
        for n, texts in ((1, (same,) * 4), (2, (same, same, turn, turn)), (3, (same, same, same, turn)), (4, (same, same, turn, same))):
            db.executemany("INSERT INTO statute_versions VALUES(41,?,?,'보기',?,'1','일부개정',?,?)", [
                (f"제{n}조", n * 100, t.format(n), a, b) for t, a, b in zip(texts, days, days[1:])])
        db.executemany("INSERT INTO statute_versions VALUES(42,?,?,'보기',?,'1','일부개정',?,?)", [
            ("제1조", 100, "제1조(보기) 끝난 글이다.", "2020-01-01", "2026-12-01"), ("제1조", 100, "제1조(보기) 새 글이다. <개정 2027.1.1>", "2027-01-01", None),
            ("제2조", 200, "제2조(보기) 오래된 글이다. <개정 2012.2.1, 2027.1.1>", "2027-01-01", None), ("제3조", 300, "제3조(보기) 처음 생길 글이다.", "2027-01-01", None)])
        db.commit()
        db.close()
        build_index.build(cls.archive, cls.index, TODAY, say=lambda *_: None)

    def db(self, today=TODAY, archive=None):
        db = LegalDB(self.index, archive or self.archive, today=lambda: today)
        self.addCleanup(db.close)
        return db

    def test_only_a_real_change_is_announced(self):
        db = self.db()
        for sort, day in ((100, None), (200, "2028-03-01"), (300, "2029-01-01"), (400, "2028-03-01")):
            with self.subTest(sort):
                a = db.article("앞법", sort)
                self.assertEqual(a.get("upcoming", {}).get("effective_from"), day)
                self.assertFalse(a["not_yet"])
        self.assertIn("바뀐 글", db.article("앞법", 300)["upcoming"]["paras"][0]["text"])
        self.assertEqual(self.db("2028-03-01").article("앞법", 400)["upcoming"]["effective_from"], "2029-01-01")
        self.assertNotIn("upcoming", self.db("2028-03-01").article("앞법", 200))

    def test_the_history_and_its_count_agree(self):
        db = self.db()
        for sort, ahead in ((100, []), (200, ["2028-03-01"]), (300, ["2029-01-01"]), (400, ["2029-01-01", "2028-03-01"])):
            with self.subTest(sort):
                h = db.history("앞법", sort)
                self.assertEqual([v["effective_from"] for v in h["versions"] if v["state"] == "future"], ahead)
                self.assertEqual(db.article("앞법", sort)["versions"], len(h["versions"]))
                self.assertEqual({i["sort"]: i["versions"] for i in db.stream("앞법", 0, 9999, limit=9)["items"]}[sort], len(h["versions"]))
                self.assertNotIn("title", h["versions"][0])
        self.assertEqual(db.history("앞법", 100, "2028-03-01")["diff"], db.history("앞법", 100)["diff"])       # 감춘 판을 골라도 같은 글끼리 맞대지 않는다
        self.assertEqual(db.history("앞법", 300, "2029-01-01")["diff"]["new"], "2029-01-01")

    def test_an_article_with_only_a_later_text(self):
        """전부터 있던 조문인지 아는 만큼만 말한다."""
        db = self.db("2026-12-29")
        seen = {s: db.article("늦은법", s) for s in (100, 200, 300)}
        self.assertTrue(all(a["not_yet"] for a in seen.values()))
        self.assertEqual({s: a["before"] for s, a in seen.items()}, {100: {"effective_from": "2020-01-01", "amended": None}, 200: {"effective_from": None, "amended": "2012-02-01"},
                                                                    300: {"effective_from": None, "amended": None}})
        alone = self.db("2026-12-29", self.archive.with_name("none.db"))
        self.assertIsNone(alone.article("늦은법", 100)["before"]["effective_from"])            # 원본이 없으면 모른다
        self.assertNotIn("before", self.db("2027-01-01").article("늦은법", 100))
        self.assertEqual([(x["sort"], x["not_yet"]) for x in db.search("처음 생길")["articles"]], [(300, "2027-01-01")])        # 색인에 있는 글은 날짜를 달아 찾아 준다


@unittest.skipUnless(HAVE_REAL and config.INDEX_DB.stat().st_size == 510_529_536, "공개한 색인과 원본이 없다")
class Real(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = LegalDB(today=lambda: "2026-12-30")
        cls.addClassCleanup(cls.db.close)

    def test_an_untouched_article_has_no_banner(self):
        """민사소송법 제187조. 색인에는 2028-03-01 판이 따로 있지만 글은 한 글자도 다르지 않다."""
        with self.db._ix.get() as c:
            law_id = self.db.laws["민사소송법"]["law_id"]
            rows = c.execute("SELECT title, body, effective_from FROM articles WHERE law_id=? AND sort=18700 ORDER BY effective_from", (law_id,)).fetchall()
        self.assertEqual([r["effective_from"] for r in rows], ["2026-10-02", "2028-03-01"])
        self.assertEqual(tuple(rows[0])[:2], tuple(rows[1])[:2])
        a = self.db.article("민사소송법", 18700)
        self.assertNotIn("upcoming", a)
        h = self.db.history("민사소송법", 18700)
        self.assertEqual(([v["state"] for v in h["versions"]], a["versions"]), (["now", "past"], 2))

    def test_a_real_change_still_has_one(self):
        for law, sort, day, word in (("민사소송법", 18200, "2028-03-01", None), ("상법", 34200, "2027-01-01", None), ("형사소송법", 5902, "2027-12-31", None)):
            with self.subTest(f"{law} {sort}"):
                a = self.db.article(law, sort)
                self.assertEqual(a["upcoming"]["effective_from"], day)
                self.assertNotEqual("".join(p["text"] for p in a["paras"]), "".join(p["text"] for p in a["upcoming"]["paras"]))
                self.assertIn(day, [v["effective_from"] for v in self.db.history(law, sort)["versions"] if v["state"] == "future"])

    def test_no_banner_anywhere_repeats_the_current_text(self):
        kept = dropped = 0
        with self.db._ix.get() as c:
            both = c.execute("SELECT DISTINCT n.law_id, n.sort FROM articles n JOIN articles f USING(law_id, sort) WHERE n.effective_from<=? AND (n.effective_to IS NULL OR n.effective_to>?) "
                             "AND f.effective_from>?", ("2026-12-30",) * 3).fetchall()
            for law_id, sort in both:
                now, ahead = self.db._row(c, law_id, sort), self.db._ahead(c, law_id, sort)
                turns = real_changes(now, ahead)
                kept, dropped = kept + bool(turns), dropped + (not turns)
                if turns:
                    before = [now, *ahead][ahead.index(turns[0])]
                    self.assertFalse(same_text(before, turns[0]))
        self.assertGreater(kept, 2000)
        self.assertGreater(dropped, 19_000)                                   # 이만큼이 헛되이 떠 있었다

    def test_annual_leave_is_not_called_new(self):
        a = self.db.article("근로기준법", 6000)
        self.assertEqual((a["not_yet"], a["effective_from"], a["before"]["effective_from"]), (True, "2027-01-01", "2024-10-22"))
        first = self.db.search("연차 유급휴가")["articles"][0]
        self.assertEqual((first["law"], first["sort"], first["not_yet"]), ("근로기준법", 6000, "2027-01-01"))


if __name__ == "__main__":
    unittest.main()
