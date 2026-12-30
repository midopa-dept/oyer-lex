"""법의 짜임(편·장·절·관): 원문에서 제목 읽기, 색인에 넣기, 원문이 없을 때, 제목이 없는 법."""
import contextlib
import json
import re
import sqlite3
import tempfile
import unittest
import zlib
from pathlib import Path
from xml.etree import ElementTree

from support import EVIL, TODAY, config, make_archive, needs_real
import build_index
from legal_db import LegalDB
from legal_outline import CORE_OUTLINES, LEVELS, build_sections, read_headings
from legal_text import CORE_LAWS


def unit(num, kind, text, sub="", cdata=True):
    body = f"<![CDATA[{text}]]>" if cdata else text.replace("<", "&lt;")
    return (f'<조문단위 조문키="{num}"><조문번호>{num}</조문번호>' + (f"<조문가지번호>{sub}</조문가지번호>" if sub else "")
            + f"<조문여부>{kind}</조문여부><조문내용>{body}</조문내용></조문단위>")


XML = "<법령><조문>" + "".join([
    unit(1, "전문", "제1편 총칙"), unit(1, "전문", "    제1장 통칙 <개정 2010.1.1>"), unit(1, "조문", "제1조(목적) 이 법은 …"),
    unit(2, "조문", "제2조(정의) 제3장 어쩌고"), unit(3, "전문", "제2장 빈 장", cdata=False),
    unit(3, "전문", "제3장 사람 [본장신설 2015.3.4]\n제1절 능력"), unit(3, "조문", "제3조(능력) …"), unit(3, "조문", "제3조의2(특례) …", sub="2"),
    unit(4, "전문", "제3장의2 물건 <신설 2020. 2. 2.>"), unit(4, "조문", "제4조(물건) …"),
    unit(5, "전문", "제2편 채권"), unit(5, "조문", "제5조(채권) …"), unit(6, "전문", "제3편 뒤에 조문이 없는 편")]) + "</조문></법령>"
WANT = [(1, "제1편 총칙", 100), (2, "제1장 통칙", 100), (2, "제3장 사람", 300), (3, "제1절 능력", 300), (2, "제3장의2 물건", 400), (1, "제2편 채권", 500)]


class ReadHeadings(unittest.TestCase):
    def test_xml(self):
        self.assertEqual(read_headings(XML), WANT)

    def test_json(self):
        units = [{"조문번호": "1", "조문여부": "전문", "조문내용": "제1장 총칙"}, {"조문번호": "1", "조문여부": "조문", "조문내용": "제1조"},
                 {"조문번호": "2", "조문여부": "전문", "조문내용": "제2장 벌칙 <개정 2001.1.1>"}, {"조문번호": "2", "조문가지번호": "3", "조문여부": "조문", "조문내용": "제2조의3"}]
        self.assertEqual(read_headings(json.dumps({"법령": {"조문": {"조문단위": units}}}, ensure_ascii=False)), [(2, "제1장 총칙", 100), (2, "제2장 벌칙", 203)])
        self.assertEqual(read_headings(json.dumps({"법령": {"조문": {"조문단위": units[1]}}}, ensure_ascii=False)), [])

    def test_broken_or_empty_source_gives_nothing(self):
        for raw in ("", "{", "{}", "[]", "<법령/>", "<조문단위", "<조문단위><조문여부>전문</조문여부><조문내용>제1장 끝", "제1장 총칙"):
            with self.subTest(raw):
                self.assertEqual(read_headings(raw), [])

    def test_only_headings_count(self):
        raw = "".join([unit(1, "전문", "제1조의 전문 설명"), unit(1, "전문", "부칙"), unit(1, "조문", "제1장 이라고 쓴 본문")])
        self.assertEqual(read_headings(raw), [])

    def test_markup_stays_text(self):
        self.assertEqual(read_headings(unit(1, "전문", f"제1장 {EVIL}") + unit(1, "조문", "제1조"))[0][1], f"제1장 {EVIL}")


class BuildSections(unittest.TestCase):
    def test_ranges_and_paths(self):
        rows = build_sections(WANT, [100, 200, 300, 302, 400, 500, 600])
        self.assertEqual([(r[2], r[4], r[5]) for r in rows],
                         [("제1편 총칙", 100, 400), ("제1장 통칙", 100, 200), ("제3장 사람", 300, 302), ("제1절 능력", 300, 302), ("제3장의2 물건", 400, 400), ("제2편 채권", 500, 600)])
        self.assertEqual(rows[3][3], "제1편 총칙 › 제3장 사람 › 제1절 능력")
        self.assertEqual([r[0] for r in rows], list(range(6)))

    def test_heading_without_articles_is_left_out(self):
        self.assertEqual([r[2] for r in build_sections(WANT, [100, 500])], ["제1편 총칙", "제1장 통칙", "제2편 채권"])
        self.assertEqual(build_sections(WANT, []), [])

    def test_backward_numbers_are_not_trusted(self):
        self.assertEqual([r[2] for r in build_sections([(2, "제1장 가", 500), (2, "제2장 나", 100), (2, "제3장 다", 700)], [100, 500, 700])], ["제1장 가", "제3장 다"])

    def test_core_fallback_is_well_formed(self):
        self.assertEqual(set(CORE_OUTLINES), set(CORE_LAWS[:7]))
        for law, rows in CORE_OUTLINES.items():
            with self.subTest(law):
                self.assertTrue(all(lv in LEVELS.values() and label.startswith("제") for lv, label, _ in rows))
                self.assertEqual([r[2] for r in rows], sorted(r[2] for r in rows))
        civil = build_sections(CORE_OUTLINES["민법"], range(100, 111900, 100))
        path = lambda sort: [r[3] for r in civil if r[4] <= sort <= r[5]][-1]
        self.assertEqual(path(10700), "제1편 총칙 › 제5장 법률행위 › 제2절 의사표시")
        self.assertEqual(path(75000), "제3편 채권 › 제5장 불법행위")


def add_official_source(path: Path) -> None:
    """수집본에 원문이 붙은 꼴로 바꾸고, 짜임이 있는 법(관세법)과 없는 긴 법을 넣는다."""
    with contextlib.closing(sqlite3.connect(path)) as db:
        db.execute("ALTER TABLE raw_documents ADD COLUMN raw_zlib BLOB")
        db.execute("ALTER TABLE statute_versions ADD COLUMN raw_sha256 TEXT")
        db.execute("INSERT INTO sources VALUES(3,'law.go.kr/law')")
        raws = {"new": XML.replace("제2편 채권", f"제2편 채권 {EVIL}"), "old": XML.replace("제1편 총칙", "제1편 옛 총칙"), "later": XML.replace("제1편 총칙", "제1편 앞날 총칙")}
        db.executemany("INSERT INTO raw_documents VALUES(?,3,?,?)", [(10 + i, k, zlib.compress(v.encode())) for i, (k, v) in enumerate(raws.items())])
        db.executemany("INSERT INTO statutes VALUES(?,?,?,?)", [(4, "관세법", "법률", None), (5, "긴 규칙", "대법원규칙", None)])
        put = lambda *r: db.execute("INSERT INTO statute_versions VALUES(?,?,?,?,?,?,?,?,?,?)", r)
        for n, sub in ((1, 0), (2, 0), (3, 0), (3, 2), (4, 0), (5, 0)):
            name = f"제{n}조" + (f"의{sub}" if sub else "")
            put(4, name, n * 100 + sub, "제목", f"{name}(제목) 옛 글이다.", "1", "제정", "2001-01-01", "2020-01-01", "old")
            put(4, name, n * 100 + sub, "제목", f"{name}(제목) 글이다.", "2", "일부개정", "2020-01-01", None, "new")
        put(4, "제9조", 900, "앞날", "제9조(앞날) 글이다.", "3", "일부개정", "2027-01-01", None, "later")
        for n in range(1, 121):
            put(5, f"제{n}조", n * 100, "제목", f"제{n}조(제목) 글이다.", "1", "제정", "2001-01-01", None, "없는 원문")
        db.commit()


class IndexedOutline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="oyer-lex-")
        cls.addClassCleanup(cls._tmp.cleanup)
        d = Path(cls._tmp.name)
        cls.archive, cls.index = d / "a.db", d / "ix.sqlite"
        make_archive(cls.archive)
        add_official_source(cls.archive)
        cls.meta = build_index.build(cls.archive, cls.index, TODAY, say=lambda *_: None)
        cls.db = LegalDB(cls.index, cls.archive, today=lambda: TODAY)
        cls.addClassCleanup(cls.db.close)

    def test_newest_source_in_force_is_read(self):
        toc = self.db.law_toc("관세법")
        self.assertEqual([(s["level"], s["label"], s["from"], s["to"], s["count"]) for s in toc["sections"]],
                         [(1, "제1편 총칙", 100, 400, 5), (2, "제1장 통칙", 100, 200, 2), (2, "제3장 사람", 300, 302, 2), (3, "제1절 능력", 300, 302, 2),
                          (2, "제3장의2 물건", 400, 400, 1), (1, f"제2편 채권 {EVIL}", 500, 900, 1)])
        self.assertTrue(toc["outline"])
        self.assertEqual(self.db.article("관세법", 302)["place"], "제1편 총칙 › 제3장 사람 › 제1절 능력")
        self.assertEqual([len(i["heads"]) for i in self.db.stream("관세법", 0, 99900)["items"]], [2, 0, 2, 0, 1, 1])

    def test_core_code_without_source_uses_the_stored_outline(self):
        self.assertEqual(self.db.article("민법", 300)["place"].split(" › ")[0], "제1편 총칙")
        # 민법 하나, 민사소송법 하나
        self.assertEqual((int(self.meta["outlined_laws"]), int(self.meta["outlined_from_source"])), (3, 1))

    def test_long_law_without_headings_is_cut_by_number(self):
        toc = self.db.law_toc("긴 규칙")
        self.assertFalse(toc["outline"])
        self.assertEqual([(s["label"], s["count"]) for s in toc["sections"]], [("제1조부터 제50조까지", 50), ("제51조부터 제100조까지", 50), ("제101조부터 제120조까지", 20)])
        self.assertIsNone(self.db.article("긴 규칙", 5000)["place"])

    def test_every_article_of_an_outlined_law_is_reachable(self):
        for law in self.db.laws:
            toc = self.db.law_toc(law)
            tops = [s for s in toc["sections"] if s["level"] == min(x["level"] for x in toc["sections"])]
            if tops:
                self.assertEqual(sum(s["count"] for s in tops), len(toc["items"]), law)


@needs_real
class RealArchive(unittest.TestCase):
    LAWS = {"상법": (6, 39), "국세기본법": (0, 10), "저작권법": (0, 14), "관세법": (0, 13), "독점규제 및 공정거래에 관한 법률": (0, 15)}

    def test_headings_match_an_independent_reading_of_the_raw_xml(self):
        """색인의 짜임을, 표준 XML 해석기로 원문을 따로 읽은 결과와 대어 본다."""
        rule = re.compile(r"제\s*\d+\s*(편|장|절|관|목|항)(?:\s*의\s*\d+)?(?:\s|$|<|\[|\()")
        with contextlib.closing(sqlite3.connect(config.db_uri(config.INDEX_DB, "mode=ro"), uri=True)) as ix, \
             contextlib.closing(build_index.open_archive(config.ARCHIVE_DB)) as a:
            ids = [r[0] for r in a.execute("SELECT source_id FROM sources WHERE code LIKE '%/law'")]
            for law, (parts, chapters) in self.LAWS.items():
                with self.subTest(law):
                    law_id = a.execute("SELECT statute_id FROM statutes WHERE name=?", (law,)).fetchone()[0]
                    got = ix.execute("SELECT level, label FROM sections WHERE law_id=? ORDER BY ord", (law_id,)).fetchall()
                    self.assertEqual((sum(x[0] == 1 for x in got), sum(x[0] == 2 for x in got)), (parts, chapters))
                    shas = [r[0] for r in a.execute("SELECT raw_sha256 FROM statute_versions WHERE statute_id=? AND effective_from<=? GROUP BY raw_sha256 "
                                                    "ORDER BY max(effective_from) DESC, max(rowid) DESC", (law_id, config.today_kst()))]
                    # 가장 새 수집본에는 제목 칸이 없는 것도 있다. 제목이 든 공식 XML 가운데 가장 새것이 기준이다
                    for sha in shas:
                        raw = next((zlib.decompress(r[0]) for i in ids if (r := a.execute(
                            "SELECT raw_zlib FROM raw_documents WHERE source_id=? AND raw_sha256=?", (i, sha)).fetchone())), b"")
                        if "<조문여부>전문<".encode() in raw:
                            break
                    units = [{x.tag: x.text for x in u} for u in ElementTree.fromstring(raw).iter("조문단위")]
                    lines = [" ".join(line.split()) for u in units if (u.get("조문여부") or "").strip() == "전문"
                             for line in (u.get("조문내용") or "").splitlines()]
                    want = [line for line in lines if rule.match(line)]
                    self.assertTrue(got)
                    at = 0
                    for _, label in got:                 # 색인의 제목은 모두 원문에 그 차례로 있다
                        at = next((i for i in range(at, len(want)) if want[i].startswith(label)), None)
                        self.assertIsNotNone(at, label)
                        at += 1
                    self.assertGreaterEqual(len(got), .9 * len(want) - 3)   # 빠진 것은 조문이 없는 빈 장뿐이다

    def test_every_article_has_a_place(self):
        with contextlib.closing(LegalDB()) as db:
            for law in self.LAWS:
                toc = db.law_toc(law)
                low = min(s["level"] for s in toc["sections"])
                self.assertEqual(sum(s["count"] for s in toc["sections"] if s["level"] == low), len(toc["items"]), law)


if __name__ == "__main__":
    unittest.main()
