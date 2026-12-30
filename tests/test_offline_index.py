"""색인만 있고 원본 DB 가 없을 때, 소스 주소 기본값, 특수 문자 폴더, getuid 가 없는 기기."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from support import ROOT, TODAY, ServerCase, StudyDB, make_archive
import build_index
from legal_db import LegalDB

CASE = {"court": "대법원", "no": "2001다10", "date": "2001-05-01"}


class IndexOnly(ServerCase):
    """미리 만든 law_search.sqlite 만 받은 사람. 죽지 않고, 안 되는 것을 안 된다고 알린다."""
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="oyer-lex-")
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name)
        make_archive(d / "a.db")
        self.index, self.archive = d / "ix.sqlite", d / "none.db"
        build_index.build(d / "a.db", self.index, TODAY, say=lambda *_: None)
        super().setUp()

    def test_statutes_and_search_work(self):
        self.assertFalse(self.get("/api/home").json["status"]["archive_present"])
        self.assertEqual(self.get("/api/article", law="민법", sort=300).status, 200)
        self.assertEqual([x["case_no"] for x in self.get("/api/search", q="2001다10").json["decisions"]], ["2001다10"])

    def test_case_pages_say_the_archive_is_missing(self):
        d = self.ok("GET", "/api/decision?court=%EB%8C%80%EB%B2%95%EC%9B%90&no=2001%EB%8B%A410&date=2001-05-01")
        self.assertEqual((d["sections"], d["missing_body"], d["archive_missing"], d["ox"]), ([], True, True, []))
        b = self.get("/api/brief", **CASE)
        self.assertEqual((b.status, b.json["archive_missing"], b.json["units"], b.json["issues"]), (200, True, [], "취소의 요건"))
        c = self.get("/api/cited-by", **CASE)
        self.assertEqual((c.status, c.json["items"], c.json["total"], c.json["earlier"]), (200, [], 0, 0))
        self.assertEqual(self.get("/api/brief", **{**CASE, "no": "1999다1"}).status, 404)

    def test_screens_explain_it(self):
        self.assertIn("d.archive_missing", self.get("/reader.js").body.decode())
        self.assertIn("b.archive_missing", self.get("/cases.js").body.decode())


class Portability(unittest.TestCase):
    def test_source_url_defaults_to_the_public_repository(self):
        def ask(value):
            env = {k: v for k, v in os.environ.items() if k != "OYER_LEX_SOURCE_URL"}
            if value is not None:
                env["OYER_LEX_SOURCE_URL"] = value
            run = subprocess.run([sys.executable, "-B", "-c", "import config; print(config.SOURCE_URL)"],
                                 cwd=ROOT, env=env, capture_output=True, text=True, timeout=30, check=True)
            return run.stdout.strip()
        repo = "https://github.com/midopa-dept/oyer-lex"
        self.assertEqual((ask(None), ask(""), ask("https://example.org/fork")), (repo, repo, "https://example.org/fork"))

    def test_folder_names_with_uri_characters(self):
        with tempfile.TemporaryDirectory(prefix="oyer-lex-") as tmp:
            d = Path(tmp) / ("법전 #1 50% (복사)" + ("" if os.name == "nt" else "?"))
            d.mkdir()
            make_archive(d / "a.db")
            build_index.build(d / "a.db", d / "ix.sqlite", TODAY, say=lambda *_: None)
            db = LegalDB(d / "ix.sqlite", d / "a.db", today=lambda: TODAY)
            try:
                self.assertTrue(db.decision("대법원", "2001다10", "2001-05-01")["sections"])
            finally:
                db.close()

    def test_study_file_opens_without_getuid(self):
        with tempfile.TemporaryDirectory(prefix="oyer-lex-") as tmp, mock.patch.dict(os.__dict__):
            os.__dict__.pop("getuid", None)                 # 윈도우에는 없다
            StudyDB(Path(tmp) / "s.sqlite").close()


if __name__ == "__main__":
    unittest.main()
