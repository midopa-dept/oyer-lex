"""tools/export_clean_archive.py: 공개할 수 있는 원본만 옮기고, 그것만으로 판례 전문이 나간다."""
import contextlib
import hashlib
import io
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from support import ROOT, TODAY, ServerCase, config, make_archive, needs_real
from test_public import LEAK, add_openrail
from test_refresh import make_real_shape

sys.path.insert(0, str(ROOT / "tools"))

import build_index  # noqa: E402
import export_clean_archive as tool  # noqa: E402
from legal_db import LegalDB  # noqa: E402


def sha(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def make_source(path: Path) -> None:
    """지어낸 원본에 실제 원본처럼 조문의 출처 해시를 달고, openrail 자료를 더한다."""
    make_archive(path)
    add_openrail(path)
    with contextlib.closing(sqlite3.connect(path)) as db, db:
        db.execute("ALTER TABLE statute_versions ADD COLUMN raw_sha256 TEXT")
        db.execute("UPDATE statute_versions SET raw_sha256='s1'")


def one(path: Path, sql: str):
    with contextlib.closing(build_index.open_archive(path)) as db:
        return db.execute(sql).fetchall()


class Export(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="oyer-lex-")
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.archive, self.out = self.dir / "a.db", self.dir / "clean.db"
        make_source(self.archive)

    def export(self, out: Path | None = None) -> dict:
        return tool.export(self.archive, out or self.out, say=lambda *_: None)

    def test_only_public_rows_and_no_broken_references(self):
        before = sha(self.archive)
        got = self.export()
        self.assertEqual(sha(self.archive), before)                              # 원본은 읽기만 한다
        self.assertEqual((got["decisions"], got["excluded_decisions"]), (3, 2))   # 13, 15 는 hf/prec 뿐
        self.assertEqual(one(self.out, "SELECT code FROM sources"), [("law.go.kr",)])
        self.assertEqual(one(self.out, "SELECT count(*) FROM raw_documents WHERE source_id<>1"), [(0,)])
        self.assertEqual(one(self.out, "SELECT count(*) FROM decisions WHERE raw_sha256 LIKE 's-%' AND raw_sha256<>'s1'"), [(0,)])
        for child, column, parent, key in tool.LINKS:
            with self.subTest(f"{child}.{column}"):
                self.assertEqual(one(self.out, f"SELECT count(*) FROM {child} WHERE {column} NOT IN (SELECT {key} FROM {parent})"), [(0,)])
        self.assertNotIn(LEAK.encode(), self.out.read_bytes())                   # 빈 자리에도 남지 않는다
        self.assertNotIn("사본이다".encode(), self.out.read_bytes())
        self.assertEqual([p.name for p in self.dir.iterdir() if "building" in p.name], [])

    def test_statute_text_of_an_unconfirmed_source_is_left_out(self):
        with contextlib.closing(sqlite3.connect(self.archive)) as db, db:
            db.execute("UPDATE statute_versions SET raw_sha256='s-hf' WHERE article='제4조'")
        self.export()
        self.assertEqual(one(self.out, "SELECT count(*) FROM statute_versions WHERE article='제4조'"), [(0,)])

    def test_real_shaped_archive_keeps_constraints(self):
        real = self.dir / "real.db"
        make_real_shape(real)
        out = self.dir / "real-clean.db"
        got = tool.export(real, out, say=lambda *_: None)
        self.assertEqual((got["decisions"], got["excluded_decisions"]), (1, 1))
        self.assertEqual(one(out, "PRAGMA foreign_key_check"), [])
        self.assertEqual(one(out, "SELECT code FROM sources ORDER BY 1"), [("law.go.kr/law",), ("law.go.kr/prec",)])
        self.assertTrue(all(note for (note,) in one(out, "SELECT license_note FROM sources")))
        kinds = "SELECT name FROM sqlite_master WHERE type IN ('index','trigger') AND sql IS NOT NULL ORDER BY 1"
        self.assertEqual(one(out, kinds), one(real, kinds))
        self.assertEqual(one(out, "SELECT count(*) FROM sqlite_master WHERE name IN ('catalog','fetch_queue','formal_rules')"), [(0,)])

    def test_verify_notices_leftovers(self):
        self.export()
        for statement, message in (("INSERT INTO decision_case_nos VALUES('9다9', 999)", "부모가 없는"),
                                   ("INSERT INTO sources VALUES(7, 'hf/prec')", "확인되지 않은")):
            with self.subTest(message), contextlib.closing(sqlite3.connect(self.out)) as db:
                db.execute(statement)
                with self.assertRaisesRegex(tool.ExportError, message):
                    tool.verify(db)
                db.rollback()

    def test_same_file_is_refused_and_archive_survives(self):
        link = self.dir / "link.db"
        if os.name == "nt":  # Unprivileged Windows runners can create hard links.
            link.hardlink_to(self.archive)
        else:
            link.symlink_to(self.archive)
        before = sha(self.archive)
        for out in (self.archive, link, Path(f"{self.archive}.prev")):
            with self.subTest(out.name), self.assertRaises(config.PathCollision):
                self.export(out)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(tool.main(["--archive", str(self.archive), "--out", str(link)]), 1)
        self.assertIn("같은 파일", err.getvalue())
        self.assertEqual(sha(self.archive), before)

    def test_failed_check_leaves_the_previous_output(self):
        self.out.write_bytes(b"earlier export")
        with mock.patch.object(tool, "verify", side_effect=tool.ExportError("점검 실패")), self.assertRaises(tool.ExportError):
            self.export()
        self.assertEqual(self.out.read_bytes(), b"earlier export")
        self.assertEqual([p.name for p in self.dir.iterdir() if "building" in p.name], [])


class ServedFromCleanArchive(ServerCase):
    """내보낸 원본 하나만으로 색인을 만들고 서버를 띄워, 남은 판례가 빠짐없이 전문으로 나오는지 본다."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="oyer-lex-")
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name)
        source = d / "full.db"
        make_source(source)
        self.archive, self.index = d / "clean.db", d / "ix.sqlite"
        tool.export(source, self.archive, say=lambda *_: None)
        source.unlink()
        build_index.build(self.archive, self.index, TODAY, say=lambda *_: None)
        super().setUp()

    def test_every_case_has_full_text_outline_and_later_cases(self):
        cases = one(self.archive, "SELECT court, case_no, decision_date FROM decisions")
        self.assertEqual(len(cases), 3)
        for court, no, day in cases:
            with self.subTest(no):
                key = {"court": court, "no": no, "date": day}          # 화면이 보내는 것처럼 적힌 번호 그대로
                got = self.get("/api/decision", **key)
                self.assertEqual(got.status, 200, got.body.decode())
                self.assertTrue(got.json["sections"] and got.json["sections"][0]["paras"])
                self.assertFalse(got.json.get("missing_body"))
                self.assertIn("outline", got.json)
                self.assertEqual(self.get("/api/cited-by", **key).status, 200)
        self.assertEqual(self.get("/api/cited-by", court="대법원", no="2001다10", date="2001-05-01").json["total"], 2)


@needs_real
class RealExport(unittest.TestCase):
    def test_clean_archive_keeps_every_public_case_byte_for_byte(self):
        with tempfile.TemporaryDirectory(prefix="oyer-lex-") as t:
            clean, index = Path(t) / "clean.db", Path(t) / "ix.sqlite"
            tool.export(config.ARCHIVE_DB, clean, say=lambda *_: None)
            columns = "SELECT decision_id, court, case_no, decision_date, body, issues, holdings, raw_sha256 FROM decisions"
            with contextlib.closing(build_index.open_archive(config.ARCHIVE_DB)) as ar:
                public = build_index.public_hashes(ar)
                want = {r[0]: hash(r) for r in ar.execute(columns) if r[-1] in public}
            with contextlib.closing(build_index.open_archive(clean)) as ar:
                have = {r[0]: hash(r) for r in ar.execute(columns)}
                sample = ar.execute("SELECT court, case_no, decision_date FROM decisions WHERE decision_id % 400 = 0").fetchall()
            self.assertEqual(have, want)
            meta = build_index.build(clean, index, config.today_kst(), say=lambda *_: None)
            self.assertEqual((meta["decisions"], meta["excluded_openrail_decisions"]), (len(want), 0))
            with contextlib.closing(LegalDB(index, clean)) as db:
                self.assertGreater(len(sample), 100)
                for court, no, day in sample:
                    got = db.decision(court, no, day)
                    self.assertTrue(got and got["sections"] and not got.get("missing_body"), no)
                    self.assertIsNotNone(db.cited_by(court, no, day), no)


if __name__ == "__main__":
    unittest.main()
