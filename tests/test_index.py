"""작은 가짜 원본으로 색인 만들기와 조문·판례 읽기를 본다."""
import contextlib
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

from support import EVIL, TODAY, make_archive
import build_index
from legal_db import IndexMissing, LegalDB, snippet


class IndexCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="oyer-lex-")
        d = Path(cls.tmp.name)
        cls.archive, cls.index = d / "a.db", d / "data/ix.sqlite"
        make_archive(cls.archive)
        # 확인 안 된 사본(hf/prec)의 처리까지 보는 시험이라 public-clean 을 끈다. 켠 쪽은 test_public.py
        cls.meta = build_index.build(cls.archive, cls.index, TODAY, say=lambda *_: None, public_clean=False)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def db(self, today=TODAY) -> LegalDB:
        db = LegalDB(self.index, self.archive, today=lambda: today)
        self.addCleanup(db.close)
        return db

    def test_counts(self):
        self.assertEqual((self.meta["articles"], self.meta["decisions"], self.meta["searchable"]), (6, 4, 3))
        self.assertEqual(list(self.index.parent.glob("*.building*")), [])

    def test_article_follows_the_date(self):
        now, later = self.db().article("민법", 100), self.db("2027-03-01").article("민법", 100)
        self.assertEqual(now["paras"][0]["text"], "지금 글이다.")
        self.assertEqual(now["upcoming"]["effective_from"], "2027-03-01")
        self.assertEqual(later["paras"][0]["text"], "앞으로 바뀔 글이다.")
        self.assertNotIn("upcoming", later)
        self.assertTrue(self.db().article("민법", 400)["not_yet"])

    def test_neighbours_and_prev_ref_skip_deleted(self):
        a = self.db().article("민법", 300)
        self.assertEqual(a["prev"]["sort"], 100)
        self.assertIsNone(a["next"])
        self.assertEqual([(r["type"], r["sort"]) for r in a["paras"][0]["refs"]], [("article", 100)])
        self.assertTrue(self.db().article("민법", 200)["deleted"])

    def test_priority_and_flags(self):
        items = self.db().linked("민법", 300)
        self.assertEqual([x["case_no"] for x in items["items"]], ["2003다20, 2003다21", "2001다10"])
        self.assertEqual((items["items"][0]["en_banc"], items["items"][1]["cited"], items["items"][1]["changed"]), (True, 2, "폐기"))
        self.assertEqual(items["hidden_unverified"], 1)

    def test_renumbered_law_goes_last_and_old_law_is_marked(self):
        got = self.db().linked("민사소송법", 100)["items"]
        self.assertEqual([(x["case_no"], x["moved"], x["old"]) for x in got], [("2003다20, 2003다21", False, True), ("2001다10", True, False)])

    def test_unverified_copy_only_by_number(self):
        db = self.db()
        self.assertNotIn("2005다30", [d["case_no"] for d in db.search("해제")["decisions"]])
        hit = db.search("2005다30")["decisions"]
        self.assertTrue(hit[0]["unverified"])

    def test_search_order_and_cursor(self):
        db = self.db()
        got, cur = [], None
        for _ in range(9):
            rows, cur = db.search_decisions(["취소"], cur, 1)
            got += [r["case_no"] for r in rows]
            if cur is None:
                break
        self.assertEqual(got, ["2003다20, 2003다21", "2001다10", "2004헌마5"])     # 요지에만 있는 것이 뒤
        self.assertEqual([r["case_no"] for r in db.search_decisions(["취소"], None, 9, en_banc=True)[0]], ["2003다20, 2003다21"])
        self.assertEqual(db.search_decisions(["취소"], "x' OR 1", 9)[0][0]["case_no"], "2003다20, 2003다21")

    def test_joined_case_number_and_prefix(self):
        db = self.db()
        self.assertEqual(db.search("2003다21")["decisions"][0]["case_no"], "2003다20, 2003다21")
        r = db.search("2003다2")
        self.assertFalse(r["exact"])
        self.assertEqual(len(r["decisions"]), 1)

    def test_near_article(self):
        r = self.db().search("민법 제9조")
        self.assertEqual([x["sort"] for x in r["near"]], [300])

    def test_brief_picks_cited_issue(self):
        b = self.db().decision_brief("대법원", "2001다10", "2001-05-01", "민법", 300)
        self.assertEqual(([u["question"] for u in b["units"]], b["total_units"]), (["취소의 요건"], 2))

    def test_decision_sections_and_links(self):
        d = self.db().decision("대법원", "2001다10", "2001-05-01")
        self.assertEqual([s["head"] for s in d["sections"]], ["주 문", "이 유"])
        self.assertIn(EVIL, d["sections"][0]["paras"][0]["text"])        # 글자 그대로 넘긴다. HTML 로 만들지 않는다.
        self.assertEqual([r["type"] for r in d["sections"][1]["paras"][0]["refs"]], ["article", "case"])
        self.assertEqual(d["changed_by"][0]["how"], "폐기")

    def test_repealed_law(self):
        self.assertEqual(self.db().law_toc("폐지된 법")["repealed_on"], "2010-01-01")
        self.assertIsNone(self.db().law_toc("없는 법"))

    def test_index_and_archive_reject_writes(self):
        db = self.db()
        with db._ix.get() as c, self.assertRaises(sqlite3.OperationalError):
            c.execute("DELETE FROM articles")
        with db._archive() as c, self.assertRaises(sqlite3.OperationalError):
            c.execute("DELETE FROM decisions")

    def test_missing_or_old_index(self):
        with self.assertRaises(IndexMissing):
            LegalDB(Path(self.tmp.name) / "none.sqlite", self.archive)
        old = Path(self.tmp.name) / "old.sqlite"
        con = sqlite3.connect(old)
        con.executescript("CREATE TABLE meta(k,v); INSERT INTO meta VALUES('schema','1')")
        con.close()
        with self.assertRaises(IndexMissing):
            LegalDB(old, self.archive)


class RebuildCase(unittest.TestCase):
    def test_archive_changed_while_building(self):
        with tempfile.TemporaryDirectory(prefix="oyer-lex-") as t:
            a, out = Path(t) / "a.db", Path(t) / "ix.sqlite"
            make_archive(a)
            out.write_bytes(b"old index")
            def touch(_):
                os.utime(a, ns=(1, 1))
            with self.assertRaises(RuntimeError):
                build_index.build(a, out, TODAY, say=touch)
            self.assertEqual(out.read_bytes(), b"old index")

    def test_stale_and_absent_archive_is_reported(self):
        with tempfile.TemporaryDirectory(prefix="oyer-lex-") as t:
            a, out = Path(t) / "a.db", Path(t) / "ix.sqlite"
            make_archive(a)
            build_index.build(a, out, TODAY, say=lambda *_: None)
            db = LegalDB(out, a, today=lambda: TODAY)
            self.assertFalse(db.status()["index_stale"])
            os.utime(a, ns=(1, 1))
            self.assertFalse(db.status()["index_stale"], "고친 시각만 다르면 같은 원본이다")
            with contextlib.closing(sqlite3.connect(a)) as con, con:
                con.execute("UPDATE statutes SET kind='법률 ' WHERE statute_id=1")
            self.assertTrue(db.status()["index_stale"])
            if os.name == "nt":  # Windows cannot rename an open SQLite database.
                db.close()
            a.rename(Path(t) / "gone.db")
            if os.name == "nt":
                db = LegalDB(out, a, today=lambda: TODAY)
            self.assertFalse(db.status()["archive_present"])
            self.assertEqual(db.article("민법", 100)["paras"][0]["text"], "지금 글이다.")   # 조문은 색인만으로 열린다
            db.close()


class Snippet(unittest.TestCase):
    def test_pieces_rebuild_the_text(self):
        t = "법률행위의 취소는 " + "가" * 40 + " 법률행위의취소"
        parts = snippet(t, ["법률행위의취소"])
        self.assertEqual("".join(x["t"] for x in parts), t)
        self.assertEqual([x["t"] for x in parts if x.get("hit")], ["법률행위의 취소", "법률행위의취소"])


if __name__ == "__main__":
    unittest.main()
