"""자료의 빈틈을 숨기지 않는지: 끊긴 시행 기간, 약칭, 나뉘지 않은 의견, 법원별 기준일, 같은 원본의 사본, 실행기."""
import contextlib
import datetime as dt
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest import mock

from support import EVIL, ROOT, TODAY, ServerCase, config, free_archive, make_archive, needs_real
import build_index
import server
from case_text import FLAT_MAX, FLAT_MIN, Outline, flat_cuts
from legal_db import LegalDB, _split_body
from legal_text import LawNames
from study_db import cut_utf16, reanchor

sys.path.insert(0, str(ROOT / "tools"))
import launch_windows  # noqa: E402

LAPSED, UNSPLIT = "시행일 경과 · 최신 원문 확인", "의견 구간 미분리(반대의견 포함 가능 · 원문 확인)"
SCOPE = "원문 검색·학습 도구이며 법률 자문이 아닙니다. 최신 효력은 국가법령정보센터 원문을 확인하세요."


def law_xml(name: str, nick: str) -> bytes:
    return zlib.compress(f"<법령><기본정보><법령명_한글><![CDATA[{name}]]></법령명_한글><법령명약칭><![CDATA[{nick}]]></법령명약칭></기본정보></법령>".encode())


class Built(unittest.TestCase):
    """지어낸 원본에 change 를 더해 색인을 만든다."""
    db: LegalDB | None = None

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="oyer-lex-")
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.archive, self.index = self.dir / "a.db", self.dir / "ix.sqlite"
        make_archive(self.archive)

    def change(self, *steps):
        with contextlib.closing(sqlite3.connect(self.archive)) as con, con:
            for sql, rows in steps:
                con.executemany(sql, rows)

    def build(self, today=TODAY, read_on=None) -> LegalDB:
        if self.db:
            self.db.close()                       # 앞서 만든 색인이 열려 있으면 윈도우에서는 새것으로 바꾸지 못한다
        self.meta = build_index.build(self.archive, self.index, today, say=lambda *_: None)
        self.db = LegalDB(self.index, self.archive, today=lambda: read_on or today)
        self.addCleanup(self.db.close)
        return self.db


VERSION = "INSERT INTO statute_versions VALUES(?,?,?,?,?,?,?,?,?)"
STATUTE = "INSERT INTO statutes VALUES(?,?,?,?)"


class Lapsed(Built):
    def setUp(self):
        super().setUp()
        self.change(
            (STATUTE, [(5, "끊긴 법", "법률", None), (6, "전부 바뀐 법", "법률", None), (7, "없어진 법", "법률", "2025-01-01")]),
            (VERSION, [
                (5, "제1조", 100, "목적", "제1조(목적) 처음 글이다.", "1", "제정", "2010-01-01", "2020-01-01"),
                (5, "제1조", 100, "목적", "제1조(목적) 마지막으로 받은 자물쇠 글이다.", "2", "일부개정", "2020-01-01", "2027-02-05"),
                (5, "제2조", 200, "준용", "제2조(준용) 제1조를 준용한다.", "2", "일부개정", "2020-01-01", "2027-02-05"),
                (6, "제1조", 100, "목적", "제1조(목적) 새 글이다.", "2", "전부개정", "2022-01-01", None),
                (6, "제9조", 900, "옛 조문", "제9조(옛 조문) 개정으로 없어진 글이다.", "1", "제정", "2010-01-01", "2022-01-01"),
                (7, "제1조", 100, "목적", "제1조(목적) 폐지된 글이다.", "1", "제정", "2010-01-01", "2025-01-01")]))

    def look(self, db, lapsed):
        a = db.article("끊긴 법", 100)
        self.assertIn("마지막으로 받은", a["paras"][0]["text"])
        self.assertEqual((a["lapsed_on"], a["not_yet"]), (lapsed, False))
        self.assertEqual(a["next"]["sort"], 200)
        toc = db.law_toc("끊긴 법")
        self.assertEqual([x["sort"] for x in toc["items"]], [100, 200])
        self.assertEqual(toc["lapsed"], lapsed and {"count": 2, "on": lapsed})
        self.assertEqual([x["lapsed_on"] for x in db.stream("끊긴 법", 0, 99999)["items"]], [lapsed] * 2)
        hit = db.search("자물쇠")["articles"]
        self.assertEqual([(x["law"], x["lapsed"]) for x in hit], [("끊긴 법", bool(lapsed))])
        self.assertEqual(db.search("끊긴 법 1")["direct"]["lapsed_on"], lapsed)
        self.assertEqual([x["sort"] for x in db.backrefs("끊긴 법", 100)["items"]], [200])
        old = db.history("끊긴 법", 100)["versions"]
        self.assertEqual([(v["state"], v["lapsed"]) for v in old], [("now", bool(lapsed)), ("past", False)])

    def test_before_the_end_nothing_is_marked(self):
        self.look(self.build(), None)

    def test_the_last_day_and_after_an_index_built_earlier_keeps_the_text(self):
        for day, lapsed in (("2027-02-04", None), ("2027-02-05", "2027-02-05"), ("2030-01-01", "2027-02-05")):
            with self.subTest(day):
                self.look(self.build(read_on=day), lapsed)

    def test_index_built_after_the_end_keeps_the_text(self):
        db = self.build("2028-01-01")
        self.look(db, "2027-02-05")
        self.assertEqual(db.freshness()["articles_lapsed"], 2)

    def test_articles_removed_by_a_later_version_stay_removed(self):
        db = self.build()
        self.assertEqual([x["sort"] for x in db.law_toc("전부 바뀐 법")["items"]], [100])
        self.assertIsNone(db.article("전부 바뀐 법", 900))
        self.assertIsNone(db.law_toc("전부 바뀐 법")["lapsed"])

    EDITIONS = "CREATE TABLE statute_editions(statute_id INTEGER, effective_from TEXT, raw_sha256 TEXT)"

    def edition(self, *days):
        with contextlib.closing(sqlite3.connect(self.archive)) as con, con:
            con.execute(self.EDITIONS)
            con.executemany("INSERT INTO statute_editions VALUES(5,?,?)", [(d, f"판{d}") for d in days])

    def test_articles_only_removed_by_a_received_edition_do_not_linger(self):
        # 조문을 없애기만 한 개정: 그날 새로 시작하는 조문은 없지만 판은 받았다
        self.edition("2020-01-01", "2027-02-05")
        self.assertIsNotNone(self.build(read_on="2027-02-04").article("끊긴 법", 100))
        self.assertIsNone(self.build("2028-01-01").article("끊긴 법", 100))

    def test_an_edition_before_the_end_leaves_the_gap_marked(self):
        self.edition("2020-01-01", "2026-06-01")
        self.look(self.build("2028-01-01"), "2027-02-05")

    def test_repealed_law_is_not_revived(self):
        db = self.build()
        self.assertIsNone(db.article("없어진 법", 100))
        self.assertEqual(db.law_toc("없어진 법")["items"], [])

    def test_a_known_next_version_is_not_a_gap(self):
        db = self.build(read_on="2027-03-01")
        a = db.article("민법", 100)
        self.assertIn("앞으로 바뀔", a["paras"][0]["text"])
        self.assertIsNone(a["lapsed_on"])

    def test_badge_is_on_every_reading_screen(self):
        self.assertIn(f'"{LAPSED}"', (ROOT / "web/dom.js").read_text("utf-8"))
        for name in ("statute.js", "read.js", "toc.js", "app.js"):
            self.assertIn("lapsedBadge(", (ROOT / "web" / name).read_text("utf-8"), name)
        self.assertIn("lapsedNote(d)", (ROOT / "web/app.js").read_text("utf-8"))


class Callers(Built):
    """이 조문을 부르는 조문: 개정일을 넘기면 목록과 건수가 함께 바뀐다."""
    EVE, DAY = "2026-12-31", "2027-01-01"

    def setUp(self):
        super().setUp()
        old, new = ("1", "제정", "2010-01-01", self.DAY), ("2", "일부개정", self.DAY, None)
        whole = ("1", "제정", "2010-01-01", None)
        self.change(
            (STATUTE, [(5, "부름법", "법률", None)]),
            (VERSION, [(5, f"제{n}조", n * 100, "보기", f"제{n}조(보기) {text}", *when) for n, text, when in (
                (1, "제5조를 준용한다.", old), (1, "부르지 않게 바뀐 글이다.", new),
                (2, "부르지 않는 글이다.", old), (2, "제5조에 따른다.", new),
                (3, "제5조를 준용한다. 새로 생길 글이다.", new),
                (4, "제5조에 따른다.", whole), (5, "불리는 글이다.", whole),
                (6, "전조의 글을 따른다.", new),
                (7, "제5조를 준용한다.", old), (7, "제5조를 준용한다. 다른 데만 바뀌었다.", new),
                (8, "제9조에 따른다.", whole), (9, "앞으로 생길 글이다.", new))]))

    def callers(self, db, sort=500):
        """작은 쪽으로 나눠 받은 목록 전체. 조문과 이어 읽기에 적힌 건수와 같아야 한다."""
        got, cursor = [], None
        while True:
            r = db.backrefs("부름법", sort, cursor, limit=2)
            got += [x["sort"] for x in r["items"]]
            cursor = r["next"]
            if not cursor:
                break
        self.assertEqual(db.article("부름법", sort)["backrefs"], len(got))
        for a in db.stream("부름법", sort, sort)["items"]:
            self.assertEqual(a["backrefs"], len(got))
        return got

    def test_list_and_count_change_together_on_the_day(self):
        for read_on, want in ((TODAY, [100, 700, 400]), (self.EVE, [100, 700, 400]), (self.DAY, [300, 700, 200, 400, 600])):
            with self.subTest(read_on):
                self.assertCountEqual(self.callers(self.build(read_on=read_on)), want)

    def test_an_index_built_on_the_day_says_the_same(self):
        self.assertCountEqual(self.callers(self.build(self.DAY)), [300, 700, 200, 400, 600])

    def test_a_standing_article_may_call_one_that_starts_later(self):
        db = self.build(read_on=self.DAY)
        self.assertEqual(self.callers(db, 900), [800])

    def test_stored_number_is_the_one_of_the_build_day(self):
        self.build()
        with contextlib.closing(sqlite3.connect(self.index)) as con:
            self.assertEqual(con.execute("SELECT s.refs FROM stats s JOIN laws l USING(law_id) WHERE l.name='부름법' AND s.sort=500").fetchone()[0], 3)


class Nicknames(Built):
    BAR = {"국배법": "국가배상법", "행소법": "행정소송법", "행절법": "행정절차법", "헌재법": "헌법재판소법", "부등법": "부동산등기법",
           "민소법": "민사소송법", "형소법": "형사소송법", "주임법": "주택임대차보호법", "상임법": "상가건물 임대차보호법", "근기법": "근로기준법",
           "산재법": "산업재해보상보험법", "자본시장법": "자본시장과 금융투자업에 관한 법률", "회생법": "채무자 회생 및 파산에 관한 법률",
           "특가법": "특정범죄 가중처벌 등에 관한 법률", "특경법": "특정경제범죄 가중처벌 등에 관한 법률",
           "공정거래법": "독점규제 및 공정거래에 관한 법률"}

    def official(self, *laws):
        """laws: (번호, 이름, 약칭, 시행일)"""
        names = {i: n for i, n, *_ in laws}
        self.change(("ALTER TABLE raw_documents ADD COLUMN raw_zlib BLOB", [()]), ("ALTER TABLE statute_versions ADD COLUMN raw_sha256 TEXT", [()]),
                    ("INSERT INTO sources VALUES(?,?)", [(9, "law.go.kr/law")]), (STATUTE, [(i, n, "법률", None) for i, n in names.items()]),
                    ("INSERT INTO raw_documents VALUES(?,9,?,?)", [(100 + k, f"x{k}", law_xml(n, nick)) for k, (_, n, nick, _) in enumerate(laws)]),
                    ("INSERT INTO statute_versions VALUES(?,?,?,?,?,?,?,?,?,?)",
                     [(i, "제1조", 100, "목적", f"제1조(목적) {k}", "1", "제정", day, None, f"x{k}") for k, (i, _, _, day) in enumerate(laws)]))

    def test_bar_abbreviations(self):
        names = LawNames.build(sorted(set(self.BAR.values())))
        self.assertEqual({k: names.resolve(k) for k in self.BAR}, self.BAR)

    def test_official_names_from_archived_xml(self):
        self.official((21, "하도급거래 공정화에 관한 법률", "하도급법", "2020-01-01"),
                      (22, "여러 이름을 가진 법률", "가나법, 다라법/마바법·사아법", "2020-01-01"),
                      (23, "가운뎃점이 든 법률", "아동·청소년보호법", "2020-01-01"))
        db = self.build()
        for nick, law in (("하도급법", "하도급거래 공정화에 관한 법률"), ("가나법", "여러 이름을 가진 법률"), ("다라법", "여러 이름을 가진 법률"),
                          ("마바법", "여러 이름을 가진 법률"), ("사아법", "여러 이름을 가진 법률"), ("아동·청소년보호법", "가운뎃점이 든 법률")):
            self.assertEqual(db.names.resolve(nick), law, nick)
        self.assertIsNone(db.names.resolve("아동"))
        self.assertEqual(db.search("하도급법 제1조")["direct"]["law"], "하도급거래 공정화에 관한 법률")
        self.assertEqual(self.meta["official_nicknames"], 6)

    def test_collisions_are_left_out(self):
        self.official((21, "첫째 법률", "겹친법", "2020-01-01"), (22, "둘째 법률", "겹친법", "2020-01-01"), (23, "셋째 법률", "민법", "2020-01-01"),
                      (24, "넷째 법률", "민법전", "2020-01-01"))
        db = self.build()
        self.assertIsNone(db.names.resolve("겹친법"))
        self.assertEqual((db.names.resolve("민법"), db.names.resolve("민법전")), ("민법", "민법"))
        self.assertEqual(self.meta["official_nicknames"], 0)

    def test_renamed_law_uses_its_newest_source(self):
        self.official((21, "새 이름 법률", "옛약칭법", "2000-01-01"), (21, "새 이름 법률", "새약칭법", "2020-01-01"))
        db = self.build()
        self.assertEqual((db.names.resolve("새약칭법"), db.names.resolve("옛약칭법")), ("새 이름 법률", None))

    def test_unreadable_source_is_skipped(self):
        self.official((21, "하도급거래 공정화에 관한 법률", "하도급법", "2020-01-01"))
        self.change(("UPDATE raw_documents SET raw_zlib=? WHERE raw_id=100", [(b"broken",)]))
        self.assertIsNone(self.build().names.resolve("하도급법"))


SENTENCE = "이 사건 조항은 입법목적의 정당성이 인정되고 수단도 적합하므로 재산권을 침해한다고 볼 수 없다(헌재 2014. 2. 13. 2011헌바250 참조)."
FLAT = ("청 구 인 갑[주 문]심판청구를 기각한다.[이           유]1. 사건개요가. 청구인은 소를 제기하였다. " + SENTENCE * 6
        + "나. 청구인은 헌법소원을 청구하였다.2. 판단(1) 쟁점은 하나이다. " + (SENTENCE + " ") * 8 + "(2) 한편 “법률에 정한다. 다만 예외가 있다.”라고 하였다."
        + "3. 결론그러므로 주문과 같이 결정한다.4. 재판관 을, 재판관 병의 반대의견우리는 다수의견에 찬성하지 않는다. " + SENTENCE * 5 + EVIL + SENTENCE)


class Unsegmented(Built):
    def add(self, body):
        self.change(("UPDATE decisions SET body=? WHERE decision_id=14", [(body,)]))
        return self.build().decision("헌법재판소", "2004헌마5", "2004-05-01")

    def test_pieces_join_back_to_the_source(self):
        cuts = [0, *flat_cuts(FLAT), len(FLAT)]
        parts = [FLAT[a:b] for a, b in zip(cuts, cuts[1:])]
        self.assertEqual("".join(parts), FLAT)
        self.assertLess(max(map(len, parts)), 900)
        heads = [p.strip() for p in parts]
        for want in ("1. 사건개요", "가. 청구인은", "나. 청구인은", "2. 판단", "(1) 쟁점은", "(2) 한편", "3. 결론", "4. 재판관 을, 재판관 병의 반대의견", "우리는"):
            self.assertTrue(any(h.startswith(want) for h in heads), want)
        self.assertIn("4. 재판관 을, 재판관 병의 반대의견", heads)
        self.assertFalse(any(re.match(r"\d+\. \d|다만 예외|2011헌바", h) for h in heads), "날짜나 따옴표 안에서 끊었다")

    def test_ordinary_paragraphs_are_left_alone(self):
        self.assertEqual(flat_cuts((SENTENCE * 40)[:FLAT_MIN - 1]), [])
        self.assertEqual(flat_cuts("가" * 9000), [])
        self.assertEqual(flat_cuts(""), [])
        table = "┃ 갑 ┃ 을   " * 900
        cuts = [0, *flat_cuts(table), len(table)]
        self.assertLessEqual(max(b - a for a, b in zip(cuts, cuts[1:])), FLAT_MAX)

    def test_screen_gets_the_badge_and_short_paragraphs(self):
        d = self.add(FLAT)
        self.assertIs(d["unsplit_opinions"], True)
        self.assertEqual([(s["head"], s["kind"]) for s in d["sections"]], [("", ""), ("주 문", "order"), ("이 유", "reason")])
        reason = d["sections"][2]["paras"]
        self.assertGreaterEqual(len(reason), 10)
        self.assertEqual(re.sub(r"\s", "", "".join(p["text"] for s in d["sections"] for p in s["paras"])), re.sub(r"\s|\[[주이]\s*[문유]\]", "", FLAT))
        self.assertIn("4. 재판관 을, 재판관 병의 반대의견", [o["label"] for o in d["outline"]])
        for s in d["sections"]:
            for p in s["paras"]:
                for name in ("refs", "keys", "signs", "veils", "zones"):
                    for x in p.get(name, ()):
                        self.assertTrue(0 <= x["s"] < x["e"] <= len(p["text"].encode("utf-16-le")) // 2, (name, x))
        self.assertIn(f'c.unsplit_opinions && h("b", {{ class: "badge" }}, "{UNSPLIT}")', (ROOT / "web/cases.js").read_text("utf-8"))
        with contextlib.closing(sqlite3.connect(self.archive)) as con:
            self.assertEqual(con.execute("SELECT body FROM decisions WHERE decision_id=14").fetchone()[0], FLAT)

    def test_segmented_or_missing_text_has_no_badge(self):
        db = self.build()
        self.assertFalse(db.decision("대법원", "2003다20, 2003다21", "2003-05-01")["unsplit_opinions"])
        free_archive(db)
        self.archive.rename(self.dir / "gone.db")
        self.assertNotIn("unsplit_opinions", db.decision("헌법재판소", "2004헌마5", "2004-05-01"))

    def test_opinion_offsets_still_turn_at_the_right_place(self):
        lead, dissent = "【이 유】" + SENTENCE * 30, "반대한다. " + SENTENCE * 30
        out = _split_body(f"{lead}\n{dissent}", [("법정의견", None, None, 0), ("반대의견", None, "재판관 을", len(lead) + 1)])
        self.assertEqual([(s["kind"], s["law"]) for s in out], [("reason", True), ("opinion", False)])
        self.assertTrue(out[1]["paras"][0]["text"].startswith("반대한다."))

    def test_a_highlight_made_before_the_split_finds_its_words(self):
        quote = "우리는 다수의견에 찬성하지 않는다."
        at = FLAT.index(quote)
        paras = [p for s in _split_body(FLAT, []) for p in s["paras"]]
        h = reanchor([{"para": 0, "s": at, "e": at + len(quote), "quote": quote}], paras)[0]
        self.assertNotIn("lost", h)
        self.assertEqual(cut_utf16(paras[h["para"]]["text"], h["s"], h["e"]), quote)

    def test_outline_survives_a_quoted_numbered_list(self):
        o = Outline()
        got = [o.feed(t) for t in ("1. 사건", "2. 심판대상", "1. 인용한 법의 첫째 호", "3. 주장", "가. 첫째", "4. 판단", "9. 엉뚱한 번호")]
        self.assertEqual([g and g[0] for g in got], [0, 0, 0, 0, 1, 0, None])


class Freshness(Built):
    def test_each_court_has_its_own_date(self):
        m = self.build().freshness()
        self.assertEqual(m["case_cutoffs"], {"대법원": "2003-05-01", "헌법재판소": "2004-05-01"})
        self.assertEqual(list(m["case_cutoffs"]), ["대법원", "헌법재판소"])
        self.assertEqual((m["law_count"], m["articles_now"], m["articles_future"], m["article_count"]), (3, 4, 2, 6))

    def test_counts_follow_the_day(self):
        m = self.build(read_on="2027-03-01").freshness()
        self.assertEqual((m["articles_now"], m["articles_future"], m["articles_lapsed"]), (5, 0, 0))

    def test_lapsed_articles_are_not_counted_as_in_force(self):
        self.change((STATUTE, [(5, "끊긴 법", "법률", None)]),
                    (VERSION, [(5, f"제{n}조", n * 100, None, f"제{n}조 글이다.", "1", "제정", "2020-01-01", "2027-02-05") for n in (1, 2)]))
        for built, read_on, want in ((TODAY, TODAY, (6, 0, 2)), (TODAY, "2027-02-04", (6, 0, 2)), (TODAY, "2027-02-05", (4, 2, 2)),
                                     (TODAY, "2027-03-01", (5, 2, 0)), ("2027-02-05", "2027-02-05", (4, 2, 2)), ("2027-03-01", "2027-03-01", (5, 2, 0))):
            with self.subTest(built=built, read_on=read_on):
                db = self.build(built, read_on)
                m = db.freshness()
                self.assertEqual((m["articles_now"], m["articles_lapsed"], m["articles_future"]), want)
                with contextlib.closing(sqlite3.connect(self.index)) as con:                  # 세 갈래에 빠지거나 겹친 줄이 없다
                    past = con.execute("SELECT count(*) FROM articles WHERE effective_to<=?", (read_on,)).fetchone()[0]
                self.assertEqual(sum(want), m["article_count"] - past)

    def test_scope_note_and_panel(self):
        self.assertIn(f'<footer class="scope">{SCOPE}</footer>', (ROOT / "web/index.html").read_text("utf-8"))
        app = (ROOT / "web/app.js").read_text("utf-8")
        for word in ("m.case_cutoffs", "m.articles_now", "m.articles_future", "m.articles_lapsed", "시행 중인 조문", "시행일 경과"):
            self.assertIn(word, app)
        self.assertIn(SCOPE, (ROOT / "README.md").read_text("utf-8"))


class SameArchive(Built):
    def test_copy_with_another_time_is_the_same(self):
        db = self.build()
        copy = self.dir / "copy.db"
        shutil.copyfile(self.archive, copy)
        os.utime(copy, (1, 1))
        self.assertEqual(build_index.fingerprint(copy), build_index.fingerprint(self.archive))
        before = db.epoch()
        free_archive(db)
        os.replace(copy, self.archive)
        self.assertFalse(db.status()["index_stale"])
        self.assertEqual(db.epoch(), before)
        self.assertTrue(db.decision("대법원", "2001다10", "2001-05-01")["sections"])

    def test_same_size_edit_is_noticed_even_in_a_large_file(self):
        with contextlib.closing(sqlite3.connect(self.archive)) as con, con:
            con.execute("CREATE TABLE filler(x BLOB)")
            con.executemany("INSERT INTO filler VALUES(zeroblob(65536))", [()] * 100)
        db = self.build()
        size, stamp = self.archive.stat().st_size, self.archive.stat().st_mtime_ns
        self.assertGreater(size, build_index.SAMPLE * build_index.SAMPLES)
        with contextlib.closing(sqlite3.connect(self.archive)) as con, con:
            con.execute("UPDATE filler SET x=randomblob(65536) WHERE rowid=57")
        self.assertEqual(self.archive.stat().st_size, size)
        os.utime(self.archive, ns=(stamp + 10**9, stamp + 10**9))
        self.assertTrue(db.status()["index_stale"])

    def test_untouched_file_is_read_once(self):
        first = build_index.fingerprint(self.archive)
        with mock.patch("builtins.open", side_effect=AssertionError("다시 읽었다")):
            self.assertEqual(build_index.fingerprint(self.archive), first)


class Launching(Built):
    def test_forced_kill_is_reaped_and_children_speak_utf8(self):
        child = mock.Mock()
        child.poll.return_value = None
        child.wait.side_effect = [KeyboardInterrupt, subprocess.TimeoutExpired("server", 10), 0]
        with mock.patch.object(launch_windows.wait_ready, "probe", return_value=(200, "oyer-lex")), \
                mock.patch.object(launch_windows.wait_ready, "open_browser"), \
                mock.patch.object(launch_windows.subprocess, "Popen", return_value=child) as popen:
            self.assertEqual(launch_windows.serve(8796), 0)
        self.assertEqual([c[0] for c in child.method_calls if c[0] in ("wait", "kill")], ["wait", "wait", "kill", "wait"])
        self.assertEqual(popen.call_args[0][0][1:5], ["-X", "utf8", "-B", "server.py"])
        out = subprocess.run([*launch_windows.PYTHON, "-c", "print('한국어')"], capture_output=True, check=True, timeout=30,
                             env={**os.environ, "PYTHONIOENCODING": "", "PYTHONUTF8": "0", "LC_ALL": "C"}).stdout
        self.assertEqual(out.decode("utf-8").strip(), "한국어")

    def test_index_build_child_speaks_utf8(self):
        with mock.patch.object(config, "ARCHIVE_DB", self.archive), mock.patch.object(config, "INDEX_DB", self.index), \
                mock.patch.object(config, "STUDY_DB", self.dir / "s.sqlite"), mock.patch.object(launch_windows.wait_ready, "probe", return_value=None), \
                mock.patch.object(launch_windows.subprocess, "run", return_value=mock.Mock(returncode=1)) as run, contextlib.redirect_stdout(None):
            here = os.getcwd()
            try:
                self.assertEqual(launch_windows.main(), 1)
            finally:
                os.chdir(here)
        self.assertEqual(run.call_args[0][0][1:5], ["-X", "utf8", "-B", "build_index.py"])

    def start(self, port):
        self.build()
        closed = []
        with mock.patch.object(config, "ARCHIVE_DB", self.archive), mock.patch.object(config, "INDEX_DB", self.index), \
                mock.patch.object(config, "STUDY_DB", self.dir / "s.sqlite"), mock.patch.object(sys, "argv", ["server.py", "--port", str(port)]), \
                mock.patch.object(server.App, "close", autospec=True, side_effect=lambda app, real=server.App.close: (closed.append(app), real(app))), \
                contextlib.redirect_stderr(open(self.dir / "err", "w", encoding="utf-8")) as err:
            try:
                return server.main(), closed
            finally:
                err.close()

    def test_busy_port_closes_the_databases(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            s.listen(1)
            port = s.getsockname()[1]
            code, closed = self.start(port)
        self.assertEqual((code, len(closed)), (1, 1))
        self.assertIn(f"포트 {port}", (self.dir / "err").read_text("utf-8"))
        with self.assertRaises(sqlite3.ProgrammingError):
            closed[0].study.queue()
        self.assertFalse((self.dir / "s.sqlite-wal").exists(), "WAL 이 합쳐지지 않았다")

    def test_failure_before_the_app_exists_closes_what_was_opened(self):
        self.build()
        for broken in ("StudyDB", "OxCards"):
            with self.subTest(broken), mock.patch.object(server, "LegalDB") as legal, mock.patch.object(server, "StudyDB") as study, \
                    mock.patch.object(server, "OxCards") as cards:
                {"StudyDB": study, "OxCards": cards}[broken].side_effect = OSError("시험")
                with self.assertRaises(OSError):
                    server.open_app()
                legal.return_value.close.assert_called_once()
                self.assertEqual(study.return_value.close.call_count, broken == "OxCards")

    def test_downloaded_archive_name_is_found(self):
        d = self.dir / "data"
        d.mkdir()
        self.assertEqual(config.default_archive(d).name, "legal_archive.db")
        (d / "legal_archive.public-clean.db").touch()
        self.assertEqual(config.default_archive(d).name, "legal_archive.public-clean.db")
        (d / "legal_archive.db").touch()
        self.assertEqual(config.default_archive(d).name, "legal_archive.db")

    def test_guides_point_at_real_headings(self):
        heads = re.findall(r"^#+ (.+)$", (ROOT / "README.md").read_text("utf-8"), re.M)
        raw = (ROOT / "launch/nodata.txt").read_bytes()
        self.assertEqual(raw.count(b"\n"), raw.count(b"\r\n"))
        text = raw.decode("utf-8")
        self.assertIn("legal_archive.public-clean.db", text)
        named = re.findall(r'"([^"]+)"', text)
        self.assertEqual(named, ["자료 관리", "원본 DB 만들기"])
        named += re.findall(r'README 의 "([^"]+)" 절', (ROOT / "deploy/README_DEPLOY.md").read_text("utf-8"))
        for name in named:
            self.assertIn(name, heads)

    def test_readme_never_suggests_an_unclean_archive(self):
        for name in ("README.md", "README.en.md"):
            text = (ROOT / name).read_text("utf-8")
            runs = re.findall(r"^oyer init.*$", text, re.M)
            self.assertTrue(runs, name)
            for line in runs:
                self.assertIn("--public-clean", line)
            for count in ("5,574", "203,486", "5,332", "93,010", "1,951"):
                self.assertIn(count, text)
            for old in ("31,435", "30,680", "2,066", "95,477", "28,690", "1,135"):
                self.assertNotIn(old, text)


@needs_real
class RealCallers(unittest.TestCase):
    def test_list_and_count_agree_on_both_sides_of_a_real_amendment(self):
        """2027-01-01 에 상법 여러 조문이 바뀐다. 그 앞날과 그날, 부르는 조문의 목록과 건수를 견준다."""
        got = {}
        for day in ("2026-12-31", "2027-01-01"):
            db = LegalDB(config.INDEX_DB, config.ARCHIVE_DB, today=lambda: day)
            self.addCleanup(db.close)
            with db._ix.get() as c:
                near = [r[0] for r in c.execute("SELECT DISTINCT x.sort FROM xrefs x JOIN articles a USING(rid) WHERE x.law_id=? "
                                                "AND (a.effective_from='2027-01-01' OR a.effective_to='2027-01-01')", (db.laws["상법"]["law_id"],))]
            self.assertGreater(len(near), 5)
            for sort in {*near, 51000, 54205}:
                names, cursor = [], None
                while True:
                    r = db.backrefs("상법", sort, cursor, limit=60)
                    names += [(x["law"], x["sort"]) for x in r["items"]]
                    cursor = r["next"]
                    if not cursor:
                        break
                a = db.article("상법", sort)
                if a is not None:
                    self.assertEqual(a["backrefs"], len(names), (day, sort))
                got[day, sort] = set(names)
        self.assertTrue(any(got["2026-12-31", s] != got["2027-01-01", s] for _, s in got))

    def test_three_counts_cover_every_row(self):
        for day in (config.today_kst(), "2028-06-01"):
            db = LegalDB(config.INDEX_DB, config.ARCHIVE_DB, today=lambda: day)
            self.addCleanup(db.close)
            m = db.freshness()
            with db._ix.get() as c:
                rows, lapsed = c.execute("SELECT count(*), sum(lapses_on IS NOT NULL AND lapses_on<=?) FROM articles "
                                         "WHERE effective_to IS NULL OR effective_to>?", (day, day)).fetchone()
            self.assertEqual((m["articles_now"] + m["articles_lapsed"] + m["articles_future"], m["articles_lapsed"]), (rows, lapsed or 0))


@needs_real
class Real(ServerCase):
    def test_law_whose_text_ends_is_marked_from_that_day(self):
        """폐지되거나 새 판본을 못 실은 법은 그날부터 '시행일 경과'다. 어느 법인지는 원본마다 달라 색인에서 읽는다."""
        with contextlib.closing(sqlite3.connect(config.INDEX_DB)) as con:
            ends = con.execute("SELECT l.name, min(lapses_on), max(lapses_on), count(*) FROM articles JOIN laws l USING(law_id) WHERE lapses_on IS NOT NULL GROUP BY law_id").fetchall()
        self.assertEqual([x for x in ends if x[1] <= "2026-12-31"], [])      # 시행일 기준으로 다시 받은 원본에는 이미 끊긴 법이 없다
        whole = [(name, day) for name, day, last, _ in ends if day == last]
        self.assertTrue(whole)
        for name, day in whole[:5]:
            before = (dt.date.fromisoformat(day) - dt.timedelta(days=1)).isoformat()
            for today, want in ((before, None), (day, day)):
                with contextlib.closing(LegalDB(today=lambda: today)) as db:
                    self.assertEqual((db.law_toc(name)["lapsed"] or {}).get("on"), want, (name, today))

    def test_no_law_goes_dark_in_2030(self):
        with contextlib.closing(LegalDB(today=lambda: "2030-01-01")) as db:
            for law in ("민사소송법", "형사소송법", "형법", "상법"):
                self.assertGreater(len(db.law_toc(law)["items"]), 200, law)
            with db._ix.get() as c:                                       # 어느 법이 끊겼는지는 원본마다 다르므로 색인에서 읽는다
                gaps = c.execute("SELECT l.name, min(a.sort), a.lapses_on FROM articles a JOIN laws l USING(law_id) "
                                 "WHERE a.lapses_on>'2026-12-30' AND a.lapses_on<='2030-01-01' GROUP BY a.law_id").fetchall()
            self.assertTrue(gaps)
            for law, sort, end in gaps:
                a = db.article(law, sort)
                self.assertEqual((a["lapsed_on"], a["not_yet"], bool(a["paras"])), (end, False, True), law)

    def test_abbreviations(self):
        for nick, law in Nicknames.BAR.items():
            self.assertEqual(self.app.legal.names.resolve(nick), law)
        for nick, article in (("공정거래법 제1조", "제1조"), ("국배법 2", "제2조"), ("행소법 12", "제12조"), ("헌재법 68", "제68조"), ("중대재해처벌법 4", "제4조"), ("하도급법 1", "제1조")):
            self.assertEqual(self.app.legal.search(nick)["direct"]["article"], article, nick)
        for nick, law in (("공정거래법", "독점규제 및 공정거래에 관한 법률"), ("중대재해처벌법", "중대재해 처벌 등에 관한 법률"),
                          ("하도급법", "하도급거래 공정화에 관한 법률")):
            self.assertEqual(self.app.legal.names.resolve(nick), law)
        if len(self.app.legal.laws) > 1000:                               # 특허법은 법령 486개를 실은 원본에는 없다
            self.assertEqual(self.app.legal.names.resolve("특허법"), "특허법")
            self.assertEqual(self.app.legal.search("특허법 29")["direct"]["article"], "제29조")
        # 색인을 만들며 더한 수(official_nicknames)는 원본에 약칭이 이미 있으면 줄어든다. 실제로 풀리는 이름 전체를 센다
        with contextlib.closing(sqlite3.connect(config.INDEX_DB)) as con:
            self.assertGreaterEqual(con.execute("SELECT count(*) FROM law_alias").fetchone()[0], 500)
            self.assertEqual(con.execute("SELECT count(*) FROM law_alias WHERE name NOT IN (SELECT name FROM laws)").fetchone()[0], 0)

    def test_long_constitutional_decision(self):
        db = self.app.legal
        date = db.search("2023헌마820")["decisions"][0]["date"]
        d = db.decision("헌법재판소", "2023헌마820", date)
        self.assertIs(d["unsplit_opinions"], True)
        self.assertLess(max(len(p["text"]) for s in d["sections"] for p in s["paras"]), 2000)
        labels = [o["label"] for o in d["outline"]]
        self.assertEqual(sum("반대의견" in x for x in labels), 2)
        with db._archive() as a:
            body = a.execute("SELECT body FROM decisions WHERE case_no='2023헌마820'").fetchone()[0]
        for s in d["sections"]:
            for p in s["paras"]:
                self.assertIn(p["text"], body)

    def test_every_flat_ruling_joins_back(self):
        long = 0
        with self.app.legal._archive() as a:
            for (body,) in a.execute("SELECT body FROM decisions WHERE court='헌법재판소' AND length(body)>20000"):
                for line in body.split("\n"):
                    cuts = flat_cuts(line)
                    self.assertTrue(all(0 < x < len(line) for x in cuts) and cuts == sorted(set(cuts)))
                    long += bool(cuts)
        self.assertGreater(long, 100)

    def test_dates_of_both_courts(self):
        m = self.ok("GET", "/api/home")["meta"]
        with contextlib.closing(sqlite3.connect(config.INDEX_DB)) as con:
            self.assertEqual(m["case_cutoffs"], dict(con.execute("SELECT court, max(decided) FROM decisions GROUP BY 1")))
        self.assertEqual(json.loads(self.app.legal.meta["case_cutoffs"]), m["case_cutoffs"])


if __name__ == "__main__":
    unittest.main()
