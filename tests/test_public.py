"""public-clean: 재배포 조건이 확인되지 않은 판례는 색인에도, 원본 DB 를 통해서도 나가지 않는다."""
import contextlib
import hashlib
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from support import TODAY, ServerCase, config, make_archive, needs_real
import build_index
from legal_db import LegalDB

LEAK = "새면안되는글"
FULL = ("대법원", "2003다20, 2003다21", "2003-05-01")
OLD = ("대법원", "2001다10", "2001-05-01")
HF_ONLY = ("대법원", "2005다30", "2005-05-01")


def add_openrail(path: Path) -> None:
    """openrail 출처의 판례 하나를 온갖 파생 자료와 함께 더한다."""
    with contextlib.closing(sqlite3.connect(path)) as db, db:
        db.execute("INSERT INTO raw_documents VALUES(9, 2, 's-leak')")
        db.execute("INSERT INTO decisions VALUES(15,'대법원','2010다99',?,'2010-05-01','판결','전원합의체',1,'파기',1,?,?,?,?, 's-leak', NULL)",
                   (f"{LEAK}사건", f"{LEAK} 취소 쟁점", f"{LEAK} 취소 요지", f"【이 유】\n{LEAK} 본문", "https://www.law.go.kr/leak"))
        db.execute("INSERT INTO decision_case_nos VALUES('2010다99', 15)")
        db.execute("INSERT INTO issue_units VALUES(9, 15, 1, ?, ?, '법정의견', 1)", (f"{LEAK} 물음", f"{LEAK} 답"))
        db.execute("INSERT INTO issue_articles VALUES(9, 1, '제3조', NULL)")
        for how, note in (("cites", None), ("overrules", f"{LEAK} 폐기 범위")):
            db.execute("INSERT INTO citation_edges VALUES(15, '2001다10', ?, ?)", (how, note))
        db.execute("INSERT INTO citation_edges VALUES(15, '2003다20', 'overrules', ?)", (f"{LEAK} 폐기",))
        db.execute("INSERT INTO citation_contexts VALUES(15, '2001다10', 1, 2, ?, '법정의견')", (f"{LEAK} 문장",))


def dump(index: Path) -> str:
    with contextlib.closing(sqlite3.connect(index)) as db:
        return "\n".join(db.iterdump())


class Fixture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="oyer-lex-")
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.archive, self.index = self.dir / "a.db", self.dir / "ix.sqlite"
        make_archive(self.archive)
        add_openrail(self.archive)

    def build(self, **kw):
        return build_index.build(self.archive, self.index, TODAY, say=lambda *_: None, **kw)

    def db(self) -> LegalDB:
        db = LegalDB(self.index, self.archive, today=lambda: TODAY)
        self.addCleanup(db.close)
        return db

    def sql(self, statement, *args):
        with contextlib.closing(sqlite3.connect(self.archive)) as db, db:
            db.execute(statement, args)

    def everything(self, db: LegalDB) -> str:
        """화면이 받을 수 있는 판례 쪽 응답을 모두 모은 글."""
        got = [db.search("취소"), db.search("2010다99"), db.search("2001"), db.linked("민법", 300), db.article("민법", 300),
               db.search_decisions([LEAK], None, 9)]
        for d in (FULL, OLD, HF_ONLY, ("대법원", "2010다99", "2010-05-01")):
            got += [db.decision(*d), db.decision_brief(*d, "민법", 300), db.cited_by(*d)]
        return json.dumps(got, ensure_ascii=False, default=str)


class OneCommandStart(Fixture):
    def test_server_builds_a_public_clean_index_on_first_run(self):
        env = {**os.environ, "OYER_LEX_ARCHIVE_DB": str(self.archive), "OYER_LEX_INDEX_DB": str(self.index),
               "OYER_LEX_STUDY_DB": str(self.dir / "study.sqlite")}
        run = subprocess.run([sys.executable, "-B", str(config.ROOT / "server.py"), "--port", "0", "--max-seconds", "1"],
                             env={**env, "PYTHONIOENCODING": "utf-8"}, capture_output=True, encoding="utf-8", timeout=60)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertRegex(run.stdout, r"http://127\.0\.0\.1:\d+/")
        with contextlib.closing(sqlite3.connect(self.index)) as ix:
            self.assertEqual(ix.execute("SELECT v FROM meta WHERE k='public_clean'").fetchone(), ("1",))


class PublicClean(Fixture):
    def test_is_the_default_and_is_recorded(self):
        meta = self.build()
        self.assertEqual((meta["public_clean"], meta["excluded_openrail_decisions"], meta["excluded_other_decisions"]), (1, 2, 0))
        self.assertEqual((meta["decisions"], meta["searchable"]), (3, 3))
        with contextlib.closing(sqlite3.connect(self.index)) as ix:
            stored = dict(ix.execute("SELECT k, v FROM meta"))
        self.assertEqual((stored["public_clean"], stored["excluded_openrail_decisions"]), ("1", "2"))
        self.assertEqual((stored["statute_cutoff"], stored["case_cutoff"]), ("2020-01-01", "2004-05-01"))
        self.assertRegex(stored["built_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")

    def test_excluded_rows_and_their_derivatives_are_absent(self):
        self.build()
        with contextlib.closing(sqlite3.connect(self.index)) as ix:
            self.assertEqual(sorted(r[0] for r in ix.execute("SELECT src_id FROM decisions")), [11, 12, 14])
            self.assertEqual(ix.execute("SELECT cited FROM decisions WHERE src_id=11").fetchone()[0], 2)
            # FTS 색인에도 뺀 글의 조각이 없어야 한다
            self.assertEqual(ix.execute("SELECT count(*) FROM decisions_fts WHERE decisions_fts MATCH ?",
                                        (f'"{build_index.bigrams(LEAK)}"',)).fetchone()[0], 0)
        self.assertNotIn(LEAK, dump(self.index))
        db = self.db()
        self.assertNotIn(LEAK, self.everything(db))
        self.assertIsNone(db.decision(*HF_ONLY))
        self.assertIsNone(db.decision("대법원", "2010다99", "2010-05-01"))
        cited = db.cited_by(*OLD)
        self.assertEqual((cited["total"], cited["hidden"]), (2, 0))
        self.assertIsNone(db.decision(*FULL)["changed"])

    def test_off_keeps_them(self):
        meta = self.build(public_clean=False)
        self.assertEqual((meta["public_clean"], meta["decisions"], meta["excluded_openrail_decisions"]), (0, 5, 0))
        db = self.db()
        self.assertIn(LEAK, self.everything(db))

    def test_archive_that_changed_after_the_build_still_does_not_leak(self):
        """색인에 있는 판례라도 원본의 글이 openrail 사본으로 바뀌어 있으면 내보내지 않는다."""
        self.build()
        self.sql("UPDATE decisions SET raw_sha256='s-leak', body=?, issues=?, holdings=? WHERE decision_id IN (11, 12)",
                 f"【이 유】\n{LEAK}", LEAK, LEAK)
        self.sql("UPDATE issue_units SET question=?, holding=? WHERE decision_id IN (11, 12)", LEAK, LEAK)
        self.sql("UPDATE citation_contexts SET proposition=?", LEAK)
        db = self.db()
        self.assertNotIn(LEAK, self.everything(db))
        d = db.decision(*OLD)
        self.assertEqual((d["sections"], d["missing_body"]), ([], True))
        self.assertIsNone(db.decision_brief(*OLD, None, None))
        self.assertEqual(db.cited_by(*OLD)["total"], 1)

    def test_renumbered_archive_does_not_borrow_another_text(self):
        self.build()
        self.sql("UPDATE decisions SET decision_id=912 WHERE decision_id=12")
        self.sql("UPDATE decisions SET decision_id=12 WHERE decision_id=15")          # 옛 번호 12 가 openrail 판례가 됐다
        self.sql("UPDATE citation_contexts SET src_id=12 WHERE src_id=15")
        db = self.db()
        self.assertNotIn(LEAK, json.dumps(db.cited_by(*OLD), ensure_ascii=False))

    def test_case_added_to_the_archive_later_is_not_served(self):
        self.build()
        self.sql("INSERT INTO decisions VALUES(16,'대법원','2020다1','새 사건','2020-01-01','판결','소부',0,'기각',0,'x',NULL,'【이 유】\n글','u','s1',NULL)")
        db = self.db()
        for call in (db.decision, db.cited_by):
            self.assertIsNone(call("대법원", "2020다1", "2020-01-01"))
        self.assertIsNone(db.decision_brief("대법원", "2020다1", "2020-01-01", None, None))

    def test_unknown_source_is_left_out(self):
        self.sql("INSERT INTO sources VALUES(3, 'somewhere/else')")
        self.sql("INSERT INTO raw_documents VALUES(10, 3, 's-else')")
        self.sql("UPDATE decisions SET raw_sha256='s-else' WHERE decision_id=14")
        meta = self.build()
        self.assertEqual((meta["decisions"], meta["excluded_openrail_decisions"], meta["excluded_other_decisions"]), (2, 2, 1))

    def test_same_text_from_a_clean_source_stays(self):
        self.sql("INSERT INTO raw_documents VALUES(10, 1, 's-hf')")
        self.assertEqual(self.build()["decisions"], 4)

    def test_extra_excluded_source_is_applied_at_read_time_too(self):
        self.sql("INSERT INTO sources VALUES(3, 'hf/detc')")
        self.sql("INSERT INTO raw_documents VALUES(10, 3, 's-detc')")
        self.sql("UPDATE decisions SET raw_sha256='s-detc' WHERE decision_id=14")
        self.assertEqual(self.build()["decisions"], 3)
        meta = self.build(exclude_source_ids=[3])
        self.assertEqual((meta["decisions"], meta["excluded_source_ids"]), (2, "3"))
        self.assertEqual(self.db()._excluded_ids, [3])

    def test_command_line_default_is_public_clean(self):
        for extra, want in (([], 1), (["--no-public-clean"], 0)):
            argv = ["build_index.py", "--archive", str(self.archive), "--out", str(self.index), "--today", TODAY, *extra]
            out = io.StringIO()
            with mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(out):
                self.assertEqual(build_index.main(), 0)
            self.assertEqual(json.loads(out.getvalue().strip().splitlines()[-1])["public_clean"], want)

    def test_archive_is_not_written(self):
        before = hashlib.sha256(self.archive.read_bytes()).hexdigest()
        self.build()
        self.everything(self.db())
        self.assertEqual(hashlib.sha256(self.archive.read_bytes()).hexdigest(), before)


class Home(ServerCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="oyer-lex-")
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name)
        self.archive, self.index = d / "a.db", d / "ix.sqlite"
        make_archive(self.archive)
        build_index.build(self.archive, self.index, TODAY, say=lambda *_: None)
        super().setUp()

    def test_freshness_is_in_home(self):
        h = self.ok("GET", "/api/home")
        m = h["meta"]
        self.assertEqual((m["statute_cutoff"], m["case_cutoff"], m["law_count"], m["article_count"], m["decision_count"]),
                         ("2020-01-01", "2004-05-01", 3, 6, 3))
        self.assertTrue(m["built_at"].endswith("Z") and m["public_clean"])
        self.assertEqual(h["source_url"], config.SOURCE_URL)
        with mock.patch.object(config, "SOURCE_URL", "https://example.org/src"):
            self.assertEqual(self.ok("GET", "/api/home")["source_url"], "https://example.org/src")

    def test_screen_shows_the_dates(self):
        text = self.get("/app.js").body.decode()
        self.assertIn("기준일: 법령 ${m.statute_cutoff", text)
        self.assertIn("· 판례 ${courts || m.case_cutoff", text)


@needs_real
class RealArchive(unittest.TestCase):
    """실제 원본으로 public-clean 색인을 임시 폴더에 만들어 SQL 로 따로 세어 맞춰 본다."""

    def test_counts_and_no_openrail(self):
        with tempfile.TemporaryDirectory(prefix="oyer-lex-") as t:
            index = Path(t) / "ix.sqlite"
            meta = build_index.build(config.ARCHIVE_DB, index, config.today_kst(), say=lambda *_: None)
            with contextlib.closing(build_index.open_archive(config.ARCHIVE_DB)) as ar:
                by_code: dict[str, set] = {}
                for code, sha in ar.execute("SELECT s.code, r.raw_sha256 FROM raw_documents r JOIN sources s USING(source_id)"):
                    by_code.setdefault(sha, set()).add(code)
                rows = ar.execute("SELECT decision_id, raw_sha256 FROM decisions").fetchall()
            only_hf = {i for i, sha in rows if by_code.get(sha) == {"hf/prec"}}
            with contextlib.closing(sqlite3.connect(index)) as ix:
                kept = {i for (i,) in ix.execute("SELECT src_id FROM decisions")}
            self.assertEqual(kept & only_hf, set())
            self.assertEqual(kept, {i for i, _ in rows} - only_hf)
            self.assertEqual(meta["excluded_openrail_decisions"], len(only_hf))
            self.assertEqual(meta["excluded_other_decisions"], 0)
            with contextlib.closing(LegalDB(index, config.ARCHIVE_DB)) as db:
                with contextlib.closing(build_index.open_archive(config.ARCHIVE_DB)) as ar:
                    for i in sorted(only_hf)[:: max(1, len(only_hf) // 50)]:
                        court, no, day = ar.execute("SELECT court, case_no, decision_date FROM decisions WHERE decision_id=?", (i,)).fetchone()
                        self.assertIsNone(db.decision(court, no, day), no)


if __name__ == "__main__":
    unittest.main()
