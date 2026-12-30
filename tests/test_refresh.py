"""tools/refresh_db.py: 원자적 교체와 되돌림, Open API 뼈대(응답은 모두 지어낸 것이고 망을 쓰지 않는다)."""
import contextlib
import gc
import hashlib
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import warnings
import urllib.parse
import urllib.request
import zlib
from pathlib import Path
from unittest import mock

from support import ROOT, TODAY, ServerCase

sys.path.insert(0, str(ROOT / "tools"))

import build_index  # noqa: E402
import config  # noqa: E402
import pair_swap  # noqa: E402
import refresh_db  # noqa: E402
from study_db import StudyDB  # noqa: E402
from legal_db import IndexSwapped, LegalDB  # noqa: E402

OC = "fake-oc-7731"
OLD_DAY, NEW_DAY = "2026-12-29", "2026-12-20"


def make_real_shape(path: Path) -> None:
    """실제 스키마로 만든 작은 원본."""
    with contextlib.closing(sqlite3.connect(path)) as db, db:
        db.executescript((ROOT / "tests/archive_schema.sql").read_text("utf-8"))
        db.executemany("INSERT INTO sources(source_id, code) VALUES(?,?)", [(1, "law.go.kr/law"), (2, "law.go.kr/prec"), (9, "hf/prec")])
        for i, (src, sha) in enumerate(((1, "law"), (2, "p1"), (9, "hf1")), 1):
            db.execute("INSERT INTO raw_documents VALUES(?,?,?,?,?,1,?,NULL,'api_response')", (i, src, str(i), sha, b"x", OLD_DAY))
        db.execute("INSERT INTO statutes VALUES(1, '000001', '민법', '법률', 1, NULL)")
        db.execute("INSERT INTO statute_names(alias_key, statute_id) VALUES('민법', 1)")
        for n, body in ((750, "제750조(불법행위의 내용) 옛 배상 글이다."), (751, "제751조(재산 이외의 손해의 배상) 위자료 글이다.")):
            db.execute("INSERT INTO statute_versions(statute_id, article, sort, title, body, body_sha256, effective_from, raw_sha256) "
                       "VALUES(1,?,?,?,?,'h','1960-01-01','law')", (f"제{n}조", n * 100, "불법행위" if n == 750 else "손해배상", body))
        for did, no, sha, panel in ((1, "2000다1", "p1", None), (2, "2000다2", "hf1", None)):
            db.execute("INSERT INTO decisions(decision_id, court, case_no, case_name, decision_date, panel, issues, body, source_url, "
                       "raw_sha256, fetched_at, parser_version) VALUES(?,'대법원',?,'손해배상','2001-05-01',?,'손해배상의 요건',"
                       "'【이 유】\n옛 본문이다.','https://www.law.go.kr/x',?,?,'a/api_response')", (did, no, panel, sha, OLD_DAY))
            db.execute("INSERT INTO decision_case_nos VALUES(?,?)", (no, did))


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class FakeApi:
    """법령 하나가 바뀌고 새 판례 둘, 확인 안 된 사본 하나의 공식 글이 오는 것처럼 답한다."""

    def __init__(self, fail_on: str | None = None, auth_error: bool = False, partial: bool = False):
        self.urls: list[str] = []
        self.fail_on, self.auth_error, self.partial = fail_on, auth_error, partial

    def __call__(self, url: str) -> bytes:
        self.urls.append(url)
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
        kind = urllib.parse.urlsplit(url).path.rsplit("/", 1)[1]
        key = f"{kind}:{q['target']}"
        if self.fail_on == key:
            raise OSError(f"연결 끊김 {url}")               # 예외 글에 주소(OC 포함)가 든 경우
        if self.auth_error:
            return "<Response><msg>사용자 정보 검증에 실패하였습니다.</msg></Response>".encode()
        link = f"/DRF/lawService.do?OC={q['OC']}&amp;target=law"
        if key == "lawSearch.do:law":
            return (f"<LawSearch><totalCnt>2</totalCnt><law><법령일련번호>55</법령일련번호><법령ID>000001</법령ID>"
                    f"<법령명한글>민법</법령명한글><시행일자>20261220</시행일자><법령상세링크>{link}</법령상세링크></law>"
                    f"<law><법령일련번호>66</법령일련번호><법령ID>999999</법령ID><법령명한글>없던 법</법령명한글>"
                    f"<시행일자>20261220</시행일자></law></LawSearch>").encode()
        if key == "lawService.do:law":
            assert q["MST"] == "55", "원본에 없는 법은 받지 않는다"
            unit = lambda n, title, body: (f"<조문단위><조문번호>{n}</조문번호><조문여부>조문</조문여부><조문제목>{title}</조문제목>"
                                           f"<조문시행일자>19600101</조문시행일자><조문내용><![CDATA[{body}]]></조문내용></조문단위>")
            return ("<법령><기본정보><법령ID>000001</법령ID><법령명_한글>민법</법령명_한글><시행일자>20261220</시행일자>"
                    f"<공포일자>20261201</공포일자><공포번호>1</공포번호><제개정구분>일부개정</제개정구분><링크>{link}</링크></기본정보><조문>"
                    + unit(750, "불법행위", "제750조(불법행위) 새 배상 글이다.")
                    + ("" if self.partial else unit(751, "손해배상", "제751조(재산 이외의 손해의 배상) 위자료 글이다. <개정 2026.12.1>"))
                    + "</조문></법령>").encode()
        if key == "lawSearch.do:prec":
            rows = "".join(f"<prec><판례일련번호>{seq}</판례일련번호><사건번호>{no}</사건번호><선고일자>{day}</선고일자></prec>"
                           for seq, no, day in ((100, "2026다100", "2026.12.20"), (2, "2000다2", "2001.05.01"), (1, "2000다1", "2001.05.01")))
            return f"<PrecSearch><totalCnt>3</totalCnt>{rows}</PrecSearch>".encode()
        if key == "lawService.do:prec":
            no, day = {"100": ("2026다100", "20261220"), "2": ("2000다2", "20010501")}[q["ID"]]
            return (f"<PrecService><판례정보일련번호>{q['ID']}</판례정보일련번호><사건명>손해배상(기)</사건명><사건번호>{no}</사건번호>"
                    f"<선고일자>{day}</선고일자><법원명>대법원</법원명><판결유형>전원합의체 판결</판결유형>"
                    "<판시사항>[1] 새 손해 쟁점</판시사항><판결요지>[1] 새 요지다.</판결요지><참조조문>[1] 민법 제750조</참조조문>"
                    "<참조판례>대법원 2001. 5. 1. 선고 2000다1 판결</참조판례>"
                    "<판례내용><![CDATA[【주 문】<br/>기각한다.<br/>【이 유】<br/>민법 제750조를 본다.]]></판례내용></PrecService>").encode()
        if key == "lawSearch.do:detc":
            return ("<DetcSearch><totalCnt>1</totalCnt><Detc><헌재결정례일련번호>200</헌재결정례일련번호><종국일자>20261218</종국일자>"
                    "<사건번호>2026헌마200</사건번호></Detc></DetcSearch>").encode()
        if key == "lawService.do:detc":
            return ("<DetcService><헌재결정례일련번호>200</헌재결정례일련번호><종국일자>20261218</종국일자><사건번호>2026헌마200</사건번호>"
                    "<사건명>위헌확인</사건명><재판부구분코드>430201</재판부구분코드><판시사항>평등권 침해 여부</판시사항>"
                    "<결정요지>침해하지 않는다.</결정요지><전문>【이 유】 결정 이유다.</전문></DetcService>").encode()
        raise AssertionError(key)


POSIX_ONLY = unittest.skipIf(os.name == "nt", "갱신 도구는 macOS 와 Linux 에서만 돈다")


@POSIX_ONLY
class Base(unittest.TestCase):
    def setUp(self):
        net = mock.patch.object(urllib.request, "urlopen", side_effect=AssertionError("시험에서 망을 쓰면 안 된다"))
        net.start()
        self.addCleanup(net.stop)
        tmp = tempfile.TemporaryDirectory(prefix="oyer-lex-")
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.archive, self.out = self.dir / "a.db", self.dir / "ix.sqlite"
        make_real_shape(self.archive)
        build_index.build(self.archive, self.out, TODAY, say=lambda *_: None)

    def refresh(self, **kw):
        return refresh_db.refresh(self.archive, self.out, TODAY, say=lambda *_: None, **kw)

    def files(self):
        return sorted(p.name for p in self.dir.iterdir())

    def db(self) -> LegalDB:
        db = LegalDB(self.out, self.archive, today=lambda: TODAY)
        self.addCleanup(db.close)
        return db

    def main(self, *args, opener=None, env=None):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, env or {}), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            if not env:
                os.environ.pop(refresh_db.OC_ENV, None)
            try:
                code = refresh_db.main(["--archive", str(self.archive), "--out", str(self.out), "--today", TODAY, *args], opener=opener)
            except SystemExit as e:
                code = e.code
        return code, out.getvalue(), err.getvalue()


class AtomicSwap(Base):
    def test_success_keeps_one_previous_copy(self):
        first = sha(self.out)
        got = self.refresh()
        self.assertEqual((got["openrail_overlap"], got["decisions"]), (0, 1))
        self.assertEqual(sha(Path(f"{self.out}.prev")), first)
        second = sha(self.out)
        self.refresh()
        self.assertEqual(sha(Path(f"{self.out}.prev")), second)
        self.assertEqual(self.files(), ["a.db", "ix.sqlite", "ix.sqlite.lock", "ix.sqlite.prev"])
        self.assertIn("민750", got["smoke_ms"])
        self.assertLess(max(got["smoke_ms"].values()), refresh_db.SMOKE_MS)

    def assert_untouched(self, context, message):
        before, names = sha(self.out), self.files()
        with context, self.assertRaisesRegex((refresh_db.RefreshError, sqlite3.DatabaseError), message):
            self.refresh()
        self.assertEqual(sha(self.out), before)
        self.assertEqual([n for n in self.files() if not n.endswith(".lock")], [n for n in names if not n.endswith(".lock")])
        self.assertEqual(self.db().search("민750")["direct"]["article"], "제750조")

    def broken_build(self, damage):
        real = build_index.build_into

        def build(archive, tmp, *args, **kw):
            meta = real(archive, tmp, *args, **kw)
            damage(Path(tmp))
            return meta
        return mock.patch.object(build_index, "build_into", build)

    def test_corrupted_temp_file_is_rolled_back(self):
        def damage(tmp: Path):
            raw = bytearray(tmp.read_bytes())
            raw[4096:] = b"\x5a" * (len(raw) - 4096)          # 머리글만 남기고 뭉갠다
            tmp.write_bytes(raw)
        self.assert_untouched(self.broken_build(damage), "malformed|integrity|corrupt|not a database|vtable")

    def test_truncated_temp_file_is_rolled_back(self):
        self.assert_untouched(self.broken_build(lambda p: p.write_bytes(p.read_bytes()[:5000])), "")

    def test_empty_table_is_rolled_back(self):
        def damage(tmp):
            with contextlib.closing(sqlite3.connect(tmp)) as db, db:
                db.execute("DELETE FROM decisions")
        self.assert_untouched(self.broken_build(damage), "빈 표")

    def test_openrail_overlap_is_rolled_back(self):
        def damage(tmp):
            with contextlib.closing(sqlite3.connect(tmp)) as db, db:
                db.execute("UPDATE decisions SET src_id=2")
        self.assert_untouched(self.broken_build(damage), "확인되지 않은 판례가 1건")

    def test_slow_or_wrong_smoke_lookup_is_rolled_back(self):
        self.assert_untouched(mock.patch.object(refresh_db, "SMOKE_MS", -1.0), "느리다")

        def damage(tmp):
            with contextlib.closing(sqlite3.connect(tmp)) as db, db:
                db.execute("UPDATE articles SET sort=99999999 WHERE sort=75000")
        self.assert_untouched(self.broken_build(damage), "확인 검색 실패")

    def test_build_that_raises_leaves_no_temp_file(self):
        self.assert_untouched(mock.patch.object(build_index, "bigrams", side_effect=refresh_db.RefreshError("중간에 멈춤")), "중간에 멈춤")

    def test_pending_wal_and_second_runner_are_refused(self):
        wal = Path(f"{self.archive}-wal")
        wal.write_bytes(b"pending")
        with self.assertRaisesRegex(refresh_db.RefreshError, "-wal"):
            self.refresh()
        wal.unlink()
        with pair_swap.locked(self.out) as got:
            self.assertTrue(got)
            with self.assertRaisesRegex(refresh_db.RefreshError, "다른 갱신"):
                self.refresh()

    def test_mode_a_from_command_line(self):
        code, out, _ = self.main()
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out.strip().splitlines()[-1])["openrail_overlap"], 0)
        self.archive.unlink()
        code, _, err = self.main()
        self.assertEqual(code, 1)
        self.assertIn("그대로", err)

    def test_old_reader_does_not_open_the_new_file(self):
        db = self.db()
        with db._ix.get():
            self.refresh()
            with self.assertRaises(IndexSwapped), db._ix.get():
                pass


class SearchTables(Base):
    """전문 검색 표가 비었거나 본문 표와 어긋난 후보는 올리지 않는다."""
    assert_untouched, broken_build = AtomicSwap.assert_untouched, AtomicSwap.broken_build

    def damaged(self, *statements):
        def damage(tmp):
            with contextlib.closing(sqlite3.connect(tmp)) as db, db:
                for s in statements:
                    db.execute(s)
        return self.broken_build(damage)

    def test_emptied_search_tables_are_rejected(self):
        for table in ("articles_fts", "decisions_fts"):
            with self.subTest(table):
                self.assert_untouched(self.damaged(f"INSERT INTO {table}({table}) VALUES('delete-all')"), "전문 검색")

    def test_one_missing_row_is_rejected(self):
        self.assert_untouched(self.damaged("DELETE FROM decisions_fts_docsize"), "전문 검색|malformed|integrity")

    def test_rows_that_do_not_match_are_rejected(self):
        # 행 수와 rowid 는 맞지만 담긴 낱말이 틀린 표
        for table, columns in (("articles_fts", "title, body"), ("decisions_fts", "name, issues, holdings")):
            with self.subTest(table):
                rids = "SELECT rid FROM articles" if table == "articles_fts" else "SELECT rid FROM decisions WHERE unverified=0"
                blanks = ", ".join(["'zz'"] * len(columns.split(",")))
                self.assert_untouched(self.damaged(f"INSERT INTO {table}({table}) VALUES('delete-all')",
                                                   f"INSERT INTO {table}(rowid, {columns}) SELECT rid, {blanks} FROM ({rids})"),
                                      "찾지 못한다")


class Collision(Base):
    """원본·색인·학습 기록이 같은 파일이면 아무것도 만들거나 지우기 전에 멈춘다."""

    def snapshot(self):
        return {p.name: (os.readlink(p) if p.is_symlink() else sha(p)) for p in self.dir.iterdir()}

    def refused(self, call):
        before = self.snapshot()
        with self.assertRaises(config.PathCollision):
            call()
        self.assertEqual(self.snapshot(), before)

    def aliases(self):
        yield "같은 경로", self.archive
        link = self.dir / "link.db"
        link.symlink_to(self.archive)
        yield "심볼릭 링크", link
        hard = self.dir / "hard.db"
        os.link(self.archive, hard)
        yield "하드 링크", hard
        yield "점이 든 경로", self.dir / "." / "a.db"

    def test_archive_as_index_is_refused_by_builder_and_refresh(self):
        quiet = {"say": lambda *_: None}
        for name, alias in self.aliases():
            for call in (lambda: build_index.build(self.archive, alias, TODAY, **quiet),
                         lambda: build_index.build(alias, self.archive, TODAY, **quiet),
                         lambda: build_index.build_into(self.archive, alias, TODAY, **quiet),
                         lambda: refresh_db.refresh(self.archive, alias, TODAY, **quiet),
                         lambda: refresh_db.refresh(alias, self.archive, TODAY, **quiet),
                         lambda: refresh_db.fetch_and_refresh(self.archive, alias, TODAY, None, {}, **quiet)):
                with self.subTest(name):
                    self.refused(call)

    def test_study_file_is_never_overwritten(self):
        for study in (self.archive, self.out):
            with self.subTest(study.name), mock.patch.object(config, "STUDY_DB", study):
                self.refused(lambda: build_index.build(self.archive, self.out, TODAY, say=lambda *_: None))
                self.refused(self.refresh)

    def test_names_that_would_become_temporary_files_are_refused(self):
        for suffix in (".prev", ".lock", ".building.1", "-wal", ".refresh-tx.json"):
            with self.subTest(suffix):
                self.refused(lambda: refresh_db.refresh(self.archive, Path(f"{self.archive}{suffix}"), TODAY, say=lambda *_: None))
                self.refused(lambda: build_index.build(Path(f"{self.out}{suffix}"), self.out, TODAY, say=lambda *_: None))

    def test_command_lines_refuse_and_keep_the_archive(self):
        link = self.dir / "link.db"
        link.symlink_to(self.archive)
        before = self.snapshot()
        for alias in (self.archive, link):
            code, _, err = self.main("--out", str(alias))
            self.assertEqual(code, 1, err)
            self.assertIn("같은 파일", err)
            env = {**os.environ, "OYER_LEX_ARCHIVE_DB": str(self.archive), "OYER_LEX_STUDY_DB": str(self.dir / "s.sqlite")}
            for args, extra in ((["build_index.py", "--archive", str(self.archive), "--out", str(alias)], {}),
                                (["server.py", "--port", "0", "--max-seconds", "5"], {"OYER_LEX_INDEX_DB": str(alias)}),
                                (["server.py", "--port", "0", "--max-seconds", "5"],
                                 {"OYER_LEX_INDEX_DB": str(self.out), "OYER_LEX_STUDY_DB": str(alias)})):
                r = subprocess.run([sys.executable, "-B", str(ROOT / args[0]), *args[1:]], env={**env, **extra},
                                   capture_output=True, text=True, timeout=30)
                self.assertEqual(r.returncode, 2, f"{args[0]} {extra}: {r.stdout}{r.stderr}")
                self.assertIn("같은 파일", r.stderr)
        self.assertEqual(self.snapshot(), before)


# 새 원본과 새 색인을 바꾸는 도중의 정해진 자리에서 정리 코드 없이 죽는다
CRASH = """
import os, sys
from pathlib import Path
root, archive, out, new, today, when = sys.argv[1:]
sys.path[:0] = [root, os.path.join(root, "tools")]
import refresh_db
real = os.replace
def replace(a, b):
    if when == "before" and str(b) == archive: os._exit(77)
    real(a, b)
    if (when == "between" and str(b) == archive) or (when == "after" and str(b) == out): os._exit(77)
os.replace = replace
refresh_db.refresh(Path(archive), Path(out), today, new_archive=Path(new), say=lambda *_: None)
"""


class CrashRecovery(Base):
    def crash(self, when: str) -> Path:
        """판례가 하나 더 공개되는 새 원본으로 바꾸다가 죽는다. 새 원본 후보의 경로를 돌려준다."""
        new = Path(f"{self.archive}.building.1")
        new.write_bytes(self.archive.read_bytes())
        with contextlib.closing(sqlite3.connect(new)) as db, db:
            db.execute("UPDATE sources SET code='legacy/sc_bulk' WHERE source_id=9")
        self.old = (sha(self.archive), sha(self.out))
        self.new_archive = sha(new)
        r = subprocess.run([sys.executable, "-B", "-c", CRASH, str(ROOT), str(self.archive), str(self.out), str(new), TODAY, when],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 77, r.stderr)
        self.assertTrue(pair_swap.journal_path(self.out).exists())
        return new

    def staged_index(self) -> Path:
        (found,) = self.dir.glob("ix.sqlite.building.*")
        return found

    def reopened(self) -> LegalDB:
        with contextlib.redirect_stderr(io.StringIO()):
            return self.db()

    def assert_pair(self, decisions: int, archive_sha: str):
        db = self.reopened()
        self.assertEqual((db.status()["decisions"], db.status()["index_stale"]), (decisions, False))
        self.assertEqual(sha(self.archive), archive_sha)
        self.assertEqual([n for n in self.files() if "building" in n or "refresh-tx" in n], [])

    def test_killed_between_the_two_swaps_rolls_forward(self):
        self.crash("between")
        self.assertEqual((sha(self.archive), sha(self.out)), (self.new_archive, self.old[1]))   # 어긋난 채로 남았다
        self.assert_pair(2, self.new_archive)

    def test_without_the_staged_index_both_roll_back(self):
        self.crash("between")
        self.staged_index().unlink()
        self.assert_pair(1, self.old[0])
        self.assertEqual(sha(self.out), self.old[1])

    def test_damaged_staged_index_is_not_promoted(self):
        self.crash("between")
        self.staged_index().write_bytes(b"half written")
        self.assert_pair(1, self.old[0])

    def test_killed_before_and_after_the_swaps(self):
        for when, decisions in (("before", 1), ("after", 2)):
            with self.subTest(when):
                make = self.dir / "a.db"
                make.unlink()
                for p in self.dir.iterdir():
                    p.unlink()
                make_real_shape(self.archive)
                build_index.build(self.archive, self.out, TODAY, say=lambda *_: None)
                self.crash(when)
                self.assert_pair(decisions, self.old[0] if when == "before" else self.new_archive)

    def test_next_refresh_recovers_first(self):
        self.crash("between")
        got = self.refresh()
        self.assertEqual(got["decisions"], 2)
        self.assertFalse(pair_swap.journal_path(self.out).exists())

    def test_builder_clears_the_journal_so_it_cannot_override_later(self):
        self.crash("between")
        build_index.build(self.archive, self.out, TODAY, say=lambda *_: None)
        self.assertFalse(pair_swap.journal_path(self.out).exists())
        self.assert_pair(2, self.new_archive)

    def test_running_refresh_is_left_alone(self):
        self.crash("between")
        with pair_swap.locked(self.out):
            self.assertIsNone(pair_swap.recover(self.out))
        self.assertTrue(pair_swap.journal_path(self.out).exists())

    def test_files_changed_by_hand_are_not_touched(self):
        self.crash("between")
        self.archive.write_bytes(b"someone else's file")
        before = (sha(self.archive), sha(self.out))
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(pair_swap.recover(self.out), "stale")
        self.assertEqual((sha(self.archive), sha(self.out)), before)
        self.assertTrue(Path(f"{self.out}.refresh-tx.stale.json").exists())

    def test_index_rebuilt_by_someone_else_is_not_overwritten(self):
        self.crash("between")
        other = self.dir / "other.sqlite"
        build_index.build(self.archive, other, TODAY, say=lambda *_: None, public_clean=False)
        os.replace(other, self.out)
        newer = sha(self.out)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(pair_swap.recover(self.out), "stale")
        self.assertEqual((sha(self.archive), sha(self.out)), (self.new_archive, newer))

    def test_missing_archive_defers_recovery(self):
        self.crash("between")
        away = self.dir / "away"
        os.replace(self.archive, away)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(pair_swap.recover(self.out), "deferred")
        os.replace(away, self.archive)
        self.assert_pair(2, self.new_archive)

    def test_exception_at_the_index_swap_restores_the_archive(self):
        new = Path(f"{self.archive}.building.1")
        new.write_bytes(self.archive.read_bytes())
        before = (sha(self.archive), sha(self.out))
        real = os.replace

        def replace(a, b):
            if Path(b) == self.out:
                raise OSError("자리를 바꾸지 못함")
            real(a, b)
        with mock.patch.object(os, "replace", replace), self.assertRaises(OSError):
            self.refresh(new_archive=new)
        self.assertEqual((sha(self.archive), sha(self.out)), before)
        self.assertFalse(pair_swap.journal_path(self.out).exists())


class NoLeaks(Base):
    """실패해도 SQLite 연결을 열어 둔 채 두지 않는다."""

    def assert_closed(self, call, error):
        with warnings.catch_warnings(record=True) as seen:
            warnings.simplefilter("always", ResourceWarning)
            gc.collect()
            del seen[:]
            with self.assertRaises(error):
                call()
            gc.collect()
        self.assertEqual([str(w.message) for w in seen if issubclass(w.category, ResourceWarning)], [])

    def test_builder_that_raises(self):
        with mock.patch.object(build_index, "bigrams", side_effect=KeyError("중간")):
            self.assert_closed(lambda: build_index.build(self.archive, self.out, TODAY, say=lambda *_: None), KeyError)

    def test_reader_that_fails_to_open(self):
        with contextlib.closing(sqlite3.connect(self.out)) as db, db:
            db.execute("DROP TABLE laws")
        self.assert_closed(lambda: LegalDB(self.out, self.archive), sqlite3.OperationalError)

    def test_study_file_that_is_not_a_database(self):
        junk = self.dir / "junk.sqlite"
        junk.write_bytes(b"not a database" * 100)
        self.assert_closed(lambda: StudyDB(junk), sqlite3.DatabaseError)


class OpenLaw(Base):
    def oc_file(self, mode=0o600) -> Path:
        p = self.dir / "oc"
        p.write_text(OC + "\n", "utf-8")
        p.chmod(mode)
        return p

    def state(self):
        return sha(self.archive), sha(self.out)

    def test_dry_run_is_the_default_and_touches_nothing(self):
        def never(url):
            raise AssertionError("dry-run 은 망을 쓰지 않는다")
        before = self.state()
        for extra in ([], ["--dry-run"]):
            code, out, err = self.main("--fetch-openlaw", "--oc-file", str(self.oc_file()), *extra, opener=never)
            self.assertEqual(code, 0, err)
            plan = json.loads(out)
            self.assertEqual((plan["dry_run"], plan["statute_since"], plan["case_since"]), (True, "1959-12-02", "2000-11-02"))
            self.assertNotIn(OC, out + err)
        self.assertEqual(self.state(), before)

    def test_oc_is_never_taken_from_arguments_or_shown(self):
        for args in (["--oc", OC], [f"--oc={OC}"], [OC]):
            code, out, err = self.main("--fetch-openlaw", *args)
            self.assertEqual(code, 2)
            self.assertNotIn(OC, out + err)
        code, out, err = self.main("--fetch-openlaw", "--oc-file", OC)          # 값을 파일 이름 자리에 잘못 준 경우
        self.assertEqual(code, 1)
        self.assertNotIn(OC, out + err)

    def test_oc_file_must_be_private(self):
        code, _, err = self.main("--fetch-openlaw", "--oc-file", str(self.oc_file(0o644)))
        self.assertEqual(code, 1)
        self.assertIn("chmod 600", err)
        self.assertEqual(refresh_db.load_oc(self.oc_file()), OC)
        with mock.patch.dict(os.environ, {refresh_db.OC_ENV: OC}):
            self.assertEqual(refresh_db.load_oc(None), OC)
        with mock.patch.dict(os.environ, {refresh_db.OC_ENV: "두 줄\n값"}), self.assertRaises(refresh_db.RefreshError):
            refresh_db.load_oc(None)

    def run_fetch(self, api, *extra):
        return self.main("--fetch-openlaw", "--oc-file", str(self.oc_file()), "--execute", "--since", "2000-01-01", *extra, opener=api)

    def test_execute_adds_new_material_and_swaps_both_files(self):
        before = self.state()
        api = FakeApi()
        with mock.patch.object(refresh_db.time, "sleep"):
            code, out, err = self.run_fetch(api)
        self.assertEqual(code, 0, err)
        got = json.loads(out.strip().splitlines()[-1])
        self.assertEqual((got["swapped"], got["new_decisions"], got["replaced_decisions"], got["article_changes"], got["new_laws"]),
                         (True, 2, 1, 1, 0), got)
        self.assertEqual((sha(Path(f"{self.archive}.prev")), sha(Path(f"{self.out}.prev"))), before)
        db = self.db()
        self.assertFalse(db.status()["index_stale"])
        art = db.article("민법", 75000)
        self.assertEqual((art["paras"][0]["text"], art["effective_from"]), ("새 배상 글이다.", "2026-12-20"))
        with contextlib.closing(sqlite3.connect(self.archive)) as a:
            spans = a.execute("SELECT effective_from, effective_to FROM statute_versions WHERE article='제750조' ORDER BY 1").fetchall()
        self.assertEqual(spans, [("1960-01-01", "2026-12-20"), ("2026-12-20", None)])
        self.assertEqual(db.freshness()["case_cutoff"], "2026-12-20")
        self.assertEqual({x["case_no"] for x in db.linked("민법", 75000)["items"]}, {"2026다100", "2000다2"})
        d = db.decision("대법원", "2026다100", "2026-12-20")
        self.assertIn("새 손해 쟁점", json.dumps(d, ensure_ascii=False))
        self.assertTrue(d["en_banc"])
        self.assertTrue(db.search("2026헌마200")["exact"])
        self.assertTrue(db.search("2000다2")["exact"])                  # 확인 안 된 사본 자리에 공식 글이 들어왔다
        self.assertEqual(db.cited_by("대법원", "2000다1", "2001-05-01")["total"], 2)
        # 인증값은 어디에도 남지 않는다
        self.assertNotIn(OC, out + err)
        with contextlib.closing(sqlite3.connect(self.archive)) as a:
            for (blob,) in a.execute("SELECT raw_zlib FROM raw_documents WHERE raw_id>3"):
                self.assertNotIn(OC.encode(), zlib.decompress(blob))
        for p in self.dir.iterdir():
            if p.name != "oc":
                self.assertNotIn(OC.encode(), p.read_bytes(), p.name)
        self.assertEqual([n for n in self.files() if "building" in n], [])

        # 다시 돌리면 바꿀 것이 없고, 있던 판례의 본문은 다시 받지 않는다
        again, after = FakeApi(), self.state()
        with mock.patch.object(refresh_db.time, "sleep"):
            code, out, err = self.run_fetch(again)
        self.assertEqual(code, 0, err)
        self.assertFalse(json.loads(out.strip().splitlines()[-1])["swapped"])
        self.assertEqual(self.state(), after)
        self.assertEqual([u for u in again.urls if "lawService" in u and "target=law" not in u], [])

    def test_failures_leave_both_files_untouched(self):
        cases = (FakeApi(fail_on="lawService.do:prec"), FakeApi(fail_on="lawSearch.do:detc"), FakeApi(auth_error=True))
        for api in cases:
            before = self.state()
            with mock.patch.object(refresh_db.time, "sleep"):
                code, out, err = self.run_fetch(api)
            self.assertEqual(code, 1, out)
            self.assertNotIn(OC, out + err)
            self.assertEqual(self.state(), before)
            self.assertEqual([n for n in self.files() if "building" in n or n.endswith(".prev")], [])

    def test_truncated_law_body_is_refused(self):
        before = self.state()
        with mock.patch.object(refresh_db.time, "sleep"), mock.patch.object(refresh_db, "GONE_LIMIT", (0, 0.3)):
            code, _, err = self.run_fetch(FakeApi(partial=True))
        self.assertEqual(code, 1)
        self.assertIn("한꺼번에 사라졌다", err)
        self.assertEqual(self.state(), before)

    def test_call_budget_stops_before_swapping(self):
        before = self.state()
        with mock.patch.object(refresh_db.time, "sleep"):
            code, _, err = self.run_fetch(FakeApi(), "--max-calls", "2")
        self.assertEqual(code, 1)
        self.assertIn("호출 상한", err)
        self.assertEqual(self.state(), before)

    def test_failed_self_check_after_fetch_keeps_the_old_archive(self):
        before = self.state()
        with mock.patch.object(refresh_db.time, "sleep"), mock.patch.object(refresh_db, "SMOKE_MS", -1.0):
            code, _, _ = self.run_fetch(FakeApi())
        self.assertEqual(code, 1)
        self.assertEqual(self.state(), before)


@POSIX_ONLY
class RunningServer(ServerCase):
    """서버를 켠 채로 색인을 바꾸면 다음 요청부터 새것이 보인다."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="oyer-lex-")
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name)
        self.archive, self.index = d / "a.db", d / "ix.sqlite"
        make_real_shape(self.archive)
        build_index.build(self.archive, self.index, TODAY, say=lambda *_: None)
        super().setUp()

    def test_reload_after_swap(self):
        first = self.call("GET", "/api/home")
        self.assertEqual(first.json["meta"]["decision_count"], 1)
        with contextlib.closing(sqlite3.connect(self.archive)) as db, db:
            db.execute("UPDATE sources SET code='legacy/sc_bulk' WHERE source_id=9")
        refresh_db.refresh(self.archive, self.index, TODAY, say=lambda *_: None)
        second = self.call("GET", "/api/home")
        self.assertEqual(second.json["meta"]["decision_count"], 2)
        # 자료가 바뀌면 판 표시가 달라지고, 그대로면 같다. 없는 것을 물어도 붙는다
        self.assertNotEqual(first.headers["X-Data-Epoch"], second.headers["X-Data-Epoch"])
        missing = self.get("/api/decision", court="대법원", no="1900다1", date="1900-01-01")
        self.assertEqual((missing.status, missing.headers["X-Data-Epoch"]), (404, second.headers["X-Data-Epoch"]))

    def test_unreadable_new_file_keeps_the_old_reader(self):
        self.ok("GET", "/api/home")
        junk = self.index.with_name("junk")
        junk.write_bytes(b"not a database" * 100)
        os.replace(junk, self.index)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(self.ok("GET", "/api/home")["meta"]["decision_count"], 1)


if __name__ == "__main__":
    unittest.main()
