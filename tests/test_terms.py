"""용어 사전과 넓혀 찾기, 판례 카드. 앞은 지어낸 작은 DB 로, 뒤의 Real 은 공개한 색인(읽기 전용)으로 본다."""
import contextlib
import json
import re
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from urllib.parse import quote

from support import EVIL, HAVE_REAL, ROOT, TODAY, LegalDB, ServerCase, build_index, config, make_archive
import case_card
import legal_terms
from legal_text import LawNames, fts_query, squash
from test_reader_js import engine
from test_screens_js import DOM

KIM = "부정청탁 및 금품등 수수의 금지에 관한 법률"
ASK = "소멸시효 주장을 원용할 수 있는 자의 범위(한정 적극)"
SAY = "소멸시효가 완성된 경우 이를 주장할 수 있는 사람은 직접적인 이익을 받는 사람에 한정된다."


def small(folder: Path) -> tuple[Path, Path]:
    archive, index = folder / "a.db", folder / "ix.sqlite"
    make_archive(archive)
    db = sqlite3.connect(archive)
    db.executemany("INSERT INTO statutes VALUES(?,?,'법률',NULL)", [(31, KIM), (32, "주택임대차보호법"), (33, "상법")])
    db.execute("DELETE FROM statute_versions WHERE statute_id=1 AND sort=200")
    db.executemany("INSERT INTO statute_versions VALUES(?,?,?,?,?,'1','제정',?,NULL)", [
        (1, "제2조", 200, "신의성실", "제2조(신의성실) ①권리의 행사와 의무의 이행은 신의에 좇아 성실히 하여야 한다.\n②권리는 남용하지 못한다.", "1960-01-01"),
        (1, "제162조", 16200, "채권, 재산권의 소멸시효", "제162조(채권, 재산권의 소멸시효) 채권은 10년간 행사하지 아니하면 소멸시효가 완성한다.", "1960-01-01"),
        (1, "제406조", 40600, "채권자취소권", "제406조(채권자취소권) 채권자는 그 취소를 법원에 청구할 수 있다.", "2027-03-01"),
        (31, "제5조", 500, "부정청탁의 금지", "제5조(부정청탁의 금지) 부정청탁을 해서는 아니 된다.", "2016-09-28"),
        (31, "제8조", 800, "금품등의 수수 금지", "제8조(금품등의 수수 금지) 금품등을 받아서는 아니 된다.", "2016-09-28"),
        (32, "제3조의2", 302, "보증금의 회수", "제3조의2(보증금의 회수) 임차인은 보증금을 우선하여 변제받을 권리가 있다.", "1989-12-30"),
        (33, "제64조", 6400, "상사시효", "제64조(상사시효) 상행위로 인한 채권은 5년간 행사하지 아니하면 소멸시효가 완성한다.", "1963-01-01")])
    rows = [(41, "대법원", "2010다1", "배당이의", "2010-05-01", None, ASK, SAY, f"【주 문】\n상고를 모두 기각한다.\n【이 유】\n{ASK}"),
            (42, "대법원", "2011다2", "보증금반환", "2011-05-01", None, "[1] 임대차보증금의 반환 시기 [2] 임대차 종료 뒤 점유의 성질(소극)",
             "[1] 임대차보증금은 목적물을 돌려받을 때까지 생긴 채무를 담보한다. [2] 점유는 불법이 아니다.", "【주문】 원심판결 중 피고 패소 부분을 파기하고, 이 부분 사건을 서울고등법원에 환송한다. 나머지 상고를 기각한다. 【이유】 본다."),
            (43, "대법원", "2020도3", "부정청탁및금품등수수의금지에관한법률위반·사기·업무방해(인정된 죄명: 방조)", "2020-05-01", None, None, f"금품을 준 것이다. {EVIL}", "【주 문】 원심판결을 파기한다. 【이 유】 본다."),
            (44, "헌법재판소", "2019헌바4", EVIL, "2019-05-01", "위헌·각하", f"표현의 자유 {EVIL}", None, "【이 유】 본다.")]
    db.executemany("INSERT INTO decisions(decision_id,court,case_no,case_name,decision_date,disposition,issues,holdings,body,decision_type,is_en_banc,in_gazette,source_url,raw_sha256) "
                   "VALUES(?,?,?,?,?,?,?,?,?,'판결',0,0,'https://www.law.go.kr/q','s1')", rows)
    db.executemany("INSERT INTO decision_case_nos VALUES(?,?)", [(r[2], r[0]) for r in rows])
    db.execute("INSERT INTO issue_units VALUES(90,41,1,?,?,'법정의견',1)", (ASK, SAY))
    db.commit()
    db.close()
    build_index.build(archive, index, TODAY, say=lambda *_: None)
    return archive, index


class Small(ServerCase):
    legal_today = staticmethod(lambda: TODAY)

    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory(prefix="oyer-lex-")
        cls.addClassCleanup(tmp.cleanup)
        cls.archive, cls.index = small(Path(tmp.name))

    def find(self, q, **p):
        r = self.get("/api/search", q=q, **p)
        self.assertEqual(r.status, 200, r.body)
        return r.json

    def arts(self, r):
        return [(x["law"], x["sort"]) for x in r["articles"]]

    def test_nicknames(self):
        r = self.find("김영란법")
        self.assertEqual((r["kind"], r["law_hit"]["law"]), ("law", KIM))
        self.assertEqual(self.arts(r), [(KIM, 500), (KIM, 800)])
        self.assertEqual([d["case_no"] for d in r["decisions"]], ["2020도3"])
        for q in ("김영란법 8조", "김영란법8", "김영란법 제8조", "청탁금지법 8"):
            with self.subTest(q):
                d = self.find(q)["direct"]
                self.assertEqual((d["law"], d["sort"]), (KIM, 800))
        r = self.find("김영란법 금품")
        self.assertEqual((r["kind"], r["law"], self.arts(r)[0]), ("keyword", KIM, (KIM, 800)))
        self.assertEqual([d["case_no"] for d in r["decisions"]], ["2020도3"])
        self.assertEqual([x["law"] for x in self.ok("GET", f"/api/laws?q={quote('김영란법')}")["laws"]], [KIM])

    def test_a_term_that_starts_with_a_law_name(self):
        """'상법 …' 처럼 법 이름으로 시작해도 물음 전체가 사전의 말이면 그 말로 읽는다. 겹친 줄은 없다."""
        for q in ("임대차 대항력", "주택임대차 대항력", "상가 대항력", "보증금 회수"):
            got = self.arts(self.find(q))
            self.assertEqual(len(got), len(set(got)), q)
        self.assertEqual(self.arts(self.find("금품 김영란법"))[0], (KIM, 800))

    def test_doctrines_point_to_the_article(self):
        for q in ("신의칙", "신의성실의 원칙", "권리남용", "신의칙이란?", "민법 신의칙"):
            with self.subTest(q):
                r = self.find(q)
                self.assertEqual(self.arts(r)[0], ("민법", 200))
                self.assertTrue(r["articles"][0]["told"])
        self.assertEqual(self.find("신의칙", scope="case")["articles"], [])
        self.assertEqual([x["sort"] for x in self.find("상법 소멸시효")["articles"]], [6400])

    def test_a_future_article_says_when_it_starts(self):
        a = self.find("사해행위")["articles"][0]
        self.assertEqual((a["sort"], a["not_yet"]), (40600, "2027-03-01"))

    def test_strict_hits_are_left_alone(self):
        r = self.find("취소")
        self.assertNotIn("relaxed", r)
        self.assertNotIn("suggest", r)
        self.assertEqual(r["terms"], ["취소"])

    def test_synonyms_when_nothing_has_every_word(self):
        for q, no in (("소멸시효 원용권자", "2010다1"), ("시효원용권자", "2010다1"), ("보증금 안 돌려줌", "2011다2"), ("집주인이 보증금을 안 줘요", "2011다2")):
            with self.subTest(q):
                r = self.find(q)
                self.assertEqual([d["case_no"] for d in r["decisions"]], [no])
                self.assertEqual(r["relaxed"]["decisions"]["how"], "terms")
                self.assertTrue(r["articles"][0]["told"])
        self.assertEqual(self.arts(self.find("보증금 안 돌려줌"))[0], ("주택임대차보호법", 302))

    def test_glued_words_are_cut_and_partial_matches_come_last(self):
        r = self.find("배당이의직접적인")
        self.assertEqual((r["decisions"][0]["case_no"], r["relaxed"]["decisions"]["how"]), ("2010다1", "pieces"))
        r = self.find("배당이의 외계인")
        self.assertEqual((r["decisions"][0]["case_no"], r["relaxed"]["decisions"]["how"]), ("2010다1", "terms" if r.get("concepts") else "pieces"))
        r = self.find("직접적인 점유의성질")
        self.assertEqual(r["relaxed"]["decisions"]["how"], "any")
        self.assertEqual({d["case_no"] for d in r["decisions"]}, {"2010다1", "2011다2"})

    def test_the_case_tab_widens_the_same_way_and_pages(self):
        r = self.get("/api/decisions", q="소멸시효 원용권자").json
        self.assertEqual(([d["case_no"] for d in r["decisions"]], r["relaxed"]["how"]), (["2010다1"], "terms"))
        self.assertNotIn("relaxed", self.get("/api/decisions", q="취소").json)
        self.assertEqual(self.get("/api/decisions", q="2010다1").json, {"decisions": [], "next": None})
        for q in ("직접적인 점유의성질 외계인", "소멸시효 원용권자"):
            whole = [d["case_no"] for d in self.app.legal.find_decisions(q)[0]]
            got, cursor = [], None
            for _ in range(9):
                items, cursor, how = self.app.legal.find_decisions(q, cursor, 1)
                got += [d["case_no"] for d in items]
                self.assertTrue(how)
                if not cursor:
                    break
            self.assertEqual(got, whole)
        for bad in ("w99.0", "w0", "w0.x", "w1.999999999", "'; --"):
            self.assertEqual(self.get("/api/decisions", q="소멸시효 원용권자", cursor=bad).status, 200, bad)

    def test_only_full_bench_does_not_widen_what_was_found(self):
        r = self.get("/api/decisions", q="배당이의", en_banc=1).json
        self.assertEqual(r, {"decisions": [], "next": None})

    def test_nothing_at_all_gives_something_to_press(self):
        r = self.find("쀍뛟")
        self.assertEqual((r["articles"], r["decisions"], r["suggest"]["terms"]), ([], [], []))
        self.assertIn("신의칙", r["suggest"]["examples"])
        self.assertIn("신의칙", self.find("신으칙")["suggest"]["terms"] + self.find("신의측")["suggest"]["terms"])
        self.assertEqual(self.find("주택임대차보호볍")["suggest"]["laws"], ["주택임대차보호법"])
        self.assertTrue(self.find("ㅅㅇㅊ")["suggest"]["examples"])
        self.assertTrue(self.find("가")["too_short"])

    def test_odd_input_never_breaks(self):
        for q in ('"', "*", "NEAR(a b)", "신의칙 OR 1=1", "a" * 200, "가" * 200, "신의칙 " * 60, EVIL, "김영란법 99999조", "김영란법 0조", "안 못", "보증금 안", "{name}", "\u0000", "신의칙)("):
            with self.subTest(q[:20]):
                self.assertEqual(self.get("/api/search", q=q).status, 200)
                self.assertEqual(self.get("/api/decisions", q=q).status, 200)

    # ── 카드 ────────────────────────────────────────────────
    def card(self, no):
        return self.find(no)["decisions"][0]

    def test_cards(self):
        text = lambda ps: "".join(p["t"] for p in ps)  # noqa: E731
        a = self.card("2010다1")["brief"]
        self.assertEqual((a["title"], a["more"], a["result"], a["issue"]), ("배당이의", 0, {"t": "상고기각", "turn": False}, None))
        self.assertEqual((text(a["holding"]), a["answer"]), (SAY, "한정 적극"))
        b = self.find("점유의 성질")["decisions"][0]["brief"]
        self.assertEqual((b["result"]["t"], b["units"], text(b["issue"]), b["answer"]), ("일부 파기환송", 2, "임대차 종료 뒤 점유의 성질", "소극"))
        self.assertEqual(text(b["holding"]), "점유는 불법이 아니다.")
        c = self.card("2020도3")["brief"]
        self.assertEqual((c["title"], c["more"], c["result"]["t"]), ("부정청탁및금품등수수의금지에관한법률위반", 2, "파기"))                 # 주문이 파기뿐이다. 자판인지는 적혀 있지 않다
        d = self.card("2019헌바4")["brief"]
        self.assertEqual((d["title"].removesuffix("…"), d["result"]), (EVIL[:48], {"t": "위헌·각하", "turn": True}))

    def test_card_text_is_cut_from_the_source(self):
        """카드의 글은 원문의 조각이고, 자른 자리에는 줄임표가 있다."""
        with sqlite3.connect(self.archive) as db:
            source = {r[0]: " ".join(" ".join(x or "" for x in r[1:]).split()) for r in db.execute("SELECT case_no, case_name, issues, holdings FROM decisions")}
        db.close()
        for q in ("취소", "소멸시효 원용권자", "임대차보증금", "표현의 자유"):
            for d in self.find(q)["decisions"]:
                for k in ("issue", "holding"):
                    said = "".join(p["t"] for p in d["brief"][k] or [])
                    self.assertIn(said.removesuffix(" …"), source[d["case_no"]])

    def test_index_alone_still_gives_a_card(self):
        db = LegalDB(self.index, Path(self._tmp.name) / "none.db", today=lambda: TODAY)
        self.addCleanup(db.close)
        a = db.search("2010다1")["decisions"][0]["brief"]
        self.assertEqual((a["title"], a["result"], a["holding"], a["answer"]), ("배당이의", None, None, "한정 적극"))
        self.assertEqual("".join(p["t"] for p in a["issue"]), "소멸시효 주장을 원용할 수 있는 자의 범위")
        b = db.search("2020도3")["decisions"][0]["brief"]              # 판시사항이 없으면 색인에는 요지의 첫머리가 있다
        self.assertIsNone(b["issue"])
        self.assertTrue(b["holding"][0]["t"].startswith("금품을 준 것이다."))

    def test_excluded_sources_stay_out_of_cards(self):
        full = self.app.legal._sources([{"src_id": n, "court": "대법원", "case_no": no, "decided": day} for n, no, day in ((11, "2001다10", "2001-05-01"), (13, "2005다30", "2005-05-01"))])
        self.assertIn(11, full)
        self.assertNotIn(13, full)

    def test_another_archive_does_not_lend_its_text(self):
        """다른 원본을 이어 두어 같은 번호가 다른 사건이면, 결론과 요지를 빌리지 않고 색인의 것만 보인다."""
        ask = lambda **k: self.app.legal._sources([{"src_id": 41, "court": "대법원", "case_no": "2010다1", "decided": "2010-05-01", **k}])  # noqa: E731
        self.assertEqual(ask()[41][0]["t"], "상고기각")
        for other in ({"court": "헌법재판소"}, {"case_no": "2010다2"}, {"decided": "2010-05-02"}, {"src_id": 42}):
            with self.subTest(other):
                self.assertEqual(ask(**other), {})
        with tempfile.TemporaryDirectory(prefix="oyer-lex-") as tmp:
            swapped = Path(tmp) / "b.db"
            shutil.copyfile(self.archive, swapped)
            with contextlib.closing(sqlite3.connect(swapped)) as con, con:
                con.execute("UPDATE decisions SET case_no='2010다999', holdings='남의 요지다.' WHERE decision_id=41")
            db = LegalDB(self.index, swapped, today=lambda: TODAY)
            try:
                card = db.search("2010다1")["decisions"][0]["brief"]
            finally:
                db.close()
        self.assertEqual((card["title"], card["result"], card["holding"]), ("배당이의", None, None))

    def test_linked_cases_show_the_issue_of_that_article(self):
        for x in self.ok("GET", f"/api/linked?law={quote('민법')}&sort=300")["items"]:
            self.assertIn("brief", x)
            self.assertTrue(x["question"].startswith("".join(p["t"] for p in x["brief"]["issue"] or []).removesuffix(" …")))

    @unittest.skipUnless(engine(), "JavaScript 실행기가 없다")
    def test_screen(self):
        """화면 코드를 가짜 DOM 에 붙여 돌린다. 원문에 든 태그가 요소가 되지 않고 글자로 남는지 본다."""
        asks = [("/api/home", {})] + [("/api/search", {"q": q}) for q in ("김영란법", "소멸시효 원용권자", "2019헌바4", "점유의 성질", "쀍뛟", "신의측", "사해행위")] + [("/api/decisions", {"q": "소멸시효 원용권자"})]
        answers = {" ".join([p, *sorted(f"{k}={v}" for k, v in a.items())]): [200, self.get(p, **a).json] for p, a in asks}
        script = r"""
await import("./theme.js"); await import("./app.js"); await rest();
const texts = (el, s) => [...el.querySelectorAll(s)].map((x) => x.textContent);
for (const q of ["김영란법", "소멸시효 원용권자", "2019헌바4", "점유의 성질", "쀍뛟", "신의측", "사해행위"]) {
  const m = await visit(`#/s/${encodeURIComponent(q)}`);
  say(q, { text: m.textContent, note: texts(m, ".widened"), heads: texts(m, ".cardhead"), results: texts(m, ".result"), turn: texts(m, ".turn"), issues: texts(m, ".cardissue"), holds: texts(m, ".cardhold"),
    told: texts(m, ".told"), tries: [...m.querySelectorAll(".try")].map((x) => x.querySelectorAll("a").map((a) => decodeURIComponent(a.getAttribute("href")))), hits: texts(m, ".hit"),
    tags: [...new Set([...m.walk()].map((x) => x.tagName))], more: m.querySelectorAll(".btn").map((x) => decodeURIComponent(x.getAttribute("href") || "")) });
}
const m = await visit(`#/cases/${encodeURIComponent("소멸시효 원용권자")}`);
say("tab", { note: texts(m, ".widened"), heads: texts(m, ".cardhead") });
const { caseCard } = await import("./cases.js"), { h } = await import("./dom.js");
const bad = BAD, p = [{ t: bad }, { t: bad, hit: true }];
const card = h("div", {}, caseCard({ court: bad, case_no: bad, name: bad, date: "2020-01-01", brief: { title: bad, more: 1, units: 2, result: { t: bad }, answer: bad, issue: p, holding: p } }));
say("evil", { tags: [...new Set([...card.walk()].map((x) => x.tagName))], attrs: [...card.walk()].flatMap((x) => Object.keys(x.attrs)), count: card.textContent.split(bad).length - 1 });
say("old", h("div", {}, caseCard({ court: "대법원", case_no: "1다1", name: "옛 답", date: "2020-01-01", snippet: [{ t: "조각" }] })).textContent);
""".replace("BAD", json.dumps(EVIL))
        with tempfile.TemporaryDirectory(prefix="oyer-lex-") as tmp:
            for f in (ROOT / "web").glob("*.js"):
                shutil.copyfile(f, Path(tmp) / f.name)
            (Path(tmp) / "package.json").write_text('{"type": "module"}', "utf-8")
            (Path(tmp) / "main.js").write_text(f'const START = "#/s/", ANSWERS = {json.dumps(answers)};\n{DOM}\n{script}', "utf-8")
            run = subprocess.run([*engine(), "main.js"], cwd=tmp, capture_output=True, encoding="utf-8", timeout=60)
        seen = dict(json.loads(x) for x in run.stdout.splitlines() if x.startswith("["))
        self.assertIn("old", seen, run.stdout + run.stderr)
        self.assertEqual(seen["김영란법"]["heads"], ["부정청탁및금품등수수의금지에관한법률위반 외 22020도3파기"])
        self.assertEqual(seen["김영란법"]["told"], ["관련 조문"] * 2)
        s = seen["소멸시효 원용권자"]
        self.assertEqual((s["heads"], s["results"], s["turn"]), (["배당이의2010다1상고기각"], ["상고기각"], []))
        self.assertIn("입력한 낱말이 모두 든 판례는 없어", s["note"][0])
        self.assertIn("‘소멸시효 + 원용할수있는’", s["note"][0])
        self.assertEqual(s["holds"], [f"요지{SAY}"])
        self.assertIn("소멸시효", s["hits"])
        s = seen["점유의 성질"]
        self.assertEqual((s["issues"], s["holds"], s["turn"]), (["쟁점소극임대차 종료 뒤 점유의 성질"], ["요지점유는 불법이 아니다."], ["일부 파기환송"]))
        self.assertIn("쟁점 2개 가운데 하나", s["text"])
        self.assertEqual(seen["쀍뛟"]["tries"], [["#/s/신의칙", "#/s/소멸시효"]])
        self.assertIn("맞는 조문이나 판례가 없습니다", seen["쀍뛟"]["text"])
        self.assertIn("#/s/신의칙", sum(seen["신의측"]["tries"], []))
        self.assertIn("2027. 3. 1. 시행 예정", seen["사해행위"]["text"])
        self.assertIn(EVIL, seen["2019헌바4"]["text"])
        self.assertEqual((len(seen["tab"]["note"]), seen["tab"]["heads"]), (1, ["배당이의2010다1상고기각"]))
        for name in ("evil", *(q for q in seen if q not in ("evil", "tab", "old"))):
            self.assertFalse({"img", "script", "iframe", "svg"} & set(seen[name]["tags"]), name)
        self.assertEqual(seen["evil"]["attrs"], [])
        self.assertEqual(seen["evil"]["count"], 9)
        self.assertEqual(seen["old"], "옛 답1다1대법원 2020. 1. 1.쟁점조각")


class Pieces(unittest.TestCase):
    """DB 없이 보는 규칙."""

    def test_outcomes(self):
        for order, want in (("상고를 기각한다.", "상고기각"), ("상고를 모두 기각한다. 상고비용은 원고들이 부담한다.", "상고기각"), ("재항고를 각하한다.", "재항고각하"),
                            ("원심판결을 파기하고, 사건을 부산고등법원에 환송한다.", "파기환송"), ("원심판결 중 유죄 부분을 파기하고, 이 부분 사건을 서울고등법원에 환송한다. 나머지 상고를 기각한다.", "일부 파기환송"),
                            ("원심판결을 파기하고 제1심판결을 취소한다. 이 사건 소를 각하한다.", "파기자판"), ("원심판결을 파기하고, 사건을 서울행정법원으로 이송한다.", "파기이송"),
                            ("원판결을 파훼하고 사건을 대구고등법원에 환송한다.", "파기환송"), ("원고 갑의 상고를 각하하고, 원고 을의 상고를 기각한다.", "기각·각하"), ("원고의 청구를 기각한다.", "청구기각"),
                            ("상고비용은 피고가 부담한다.", None)):
            for head, tail in (("【주 문】", "【이 유】"), ("[주    문]", "[이    유]"), ("【주문】\n", "\n【이유】\n")):
                with self.subTest(order, head=head):
                    got = case_card.outcome(None, f"앞 글 상고를 각하한다. {head} {order} {tail} 재심청구를 기각한다.")
                    self.assertEqual(got and got["t"], want)
        self.assertIsNone(case_card.outcome(None, "주문이 없는 글. 상고를 기각한다."))
        self.assertEqual(case_card.outcome("헌법불합치", None), {"t": "헌법불합치", "turn": True})
        self.assertEqual(case_card.outcome("기각", "【주 문】 파기한다."), {"t": "기각", "turn": False})

    def test_orders_the_audit_caught(self):
        """실제 주문 그대로. 벌어진 띄어쓰기, 지난 절차를 부르는 말, 일부만 파기한 것."""
        for no, order, want in (
                ("86도1570", "원심판결 중 특정범죄가중처벌등에 관한 법률 위반죄에 관한 부분을 파기하 고, 이 부분 사건을 광주고등법원에 환송한다.\n나머지 상고를 기각한다.", "일부 파기환송"),
                ("2021다248893", "1. 원심판결을 파기하고, 원심에서 변경된 청구를 포함하여 제1심판결을 다음과 같이 변경한다.\n가. 이 사건 소송 중 3,210,171원을 초과하여 지급을 구하는 부분은 "
                                 "2017. 8. 24. 환송 전 원심판결이 선고됨으로써 종료되었다.\n나. 피고는 원고에게 3,210,171원을 지급하라.\n다. 원고의 나머지 청구를 기각한다.\n2. 소송총비용은 각자 부담한다.", "파기자판"),
                ("2022두53921", "원심판결의 원고 패소 부분을 파기하고, 이 부분 사건을 서울고등법원에 환송한다. 피고의 상고를 기각한다.", "일부 파기환송")):
            with self.subTest(no):
                self.assertEqual(case_card.outcome(None, f"【주 문】 {order} 【이 유】 본다."), {"t": want, "turn": True})

    def test_unclear_orders_get_no_label(self):
        for order, want in (("원심판결을 파기한다.", "파기"), ("원심판결을 파기한다. 피고인은 무죄.", "파기자판"), ("원심판결을 파 기 하고, 사건을 대구지방법원에 환 송 한다.", "파기환송"),
                            ("환송 후 원심판결을 파기하고, 사건을 서울고등법원에 환송한다.", "파기환송"), ("환송받은 원심의 판결에 대한 상고를 기각한다.", "상고기각"),
                            ("상고를 기각한다. 원심판결을 변경하여 달라는 신청을 기각한다.", "기각"),
                            ("피고 갑에 대한 원심판결을 파기하고, 이 부분 사건을 부산고등법원에 환송한다. 피고 을에 대한 원심판결을 파기하고, 제1심판결을 취소하며, 원고의 청구를 기각한다.", None),
                            ("원심판결을 파기하고, 일부는 수원지방법원에 환송하고 일부는 서울행정법원에 이송한다.", None), ("소송은 2020. 1. 1. 소취하로 종료되었다.", None), ("", None)):
            with self.subTest(order):
                self.assertEqual(case_card.read_order(order), want)

    def test_titles(self):
        for name, want in (("소유권이전등기", ("소유권이전등기", 0)), (None, ("", 0)), ("", ("", 0)),
                           ("사기·사기미수·업무방해·전자금융거래법위반·주민등록법위반", ("사기", 4)),
                           ("표시·광고의공정화에관한법률위반·업무방해·사기·횡령", ("표시·광고의공정화에관한법률위반", 3)),
                           ("폭력행위등처벌에관한법률위반(집단·흉기등상해)·상해", ("폭력행위등처벌에관한법률위반(집단·흉기등상해)", 1)),
                           ("구 총포·도검·화약류 등 단속법 제71조 제4호 등 위헌소원", ("구 총포·도검·화약류 등 단속법 제71조 제4호 등 위헌소원", 0)),
                           ("소유권이전등기[아파트 인도일이 문제된 사건]", ("소유권이전등기", 0))):
            with self.subTest(name):
                self.assertEqual(case_card.short_name(name), want)
        self.assertLessEqual(len(case_card.short_name("가" * 300)[0]), 49)

    def test_items_answers_and_cuts(self):
        self.assertEqual(case_card.split_items("[1] 하나(적극) [2] 둘"), ["[1] 하나(적극)", "[2] 둘"])
        self.assertEqual(case_card.split_items("가. 하나 나. 둘"), ["가. 하나", "나. 둘"])
        self.assertEqual(case_card.split_items("민법 제1조의 뜻"), ["민법 제1조의 뜻"])
        self.assertEqual(case_card.split_items(None), [])
        self.assertEqual(case_card.answer_of("효력이 있는지 여부(원칙적 소극)"), ("효력이 있는지 여부", "원칙적 소극"))
        self.assertEqual(case_card.answer_of("그 뜻(= 이것)"), ("그 뜻(= 이것)", None))
        long = "첫 문장은 이렇게 끝난다. " + "가" * 300
        self.assertEqual(case_card.cut(long, 20), "첫 문장은 이렇게 끝난다. …")
        self.assertTrue(case_card.cut("가" * 300, 20).endswith("가 …"))
        self.assertEqual(case_card.cut("[1] [다수의견] 짧다.", 20), "짧다.")

    def test_dictionary_is_well_formed(self):
        laws, terms = legal_terms.raw_laws(), legal_terms.raw_terms()
        self.assertGreater(len(laws), 40)
        self.assertGreater(len(terms), 300)
        said = [squash(k) + ("*" if k.endswith("*") else "") for x in (*laws, *terms) for k in {squash(k) + "*" * k.endswith("*"): k for k in x[0]}.values()]
        self.assertEqual(sorted({k for k in said if said.count(k) > 1}), [])
        for keys, _, refs, words in terms:
            self.assertTrue(refs and words and all(w for g in words for w in g), keys)
            self.assertTrue(all(fts_query(list(g)) for g in words))
        have = {k for x in terms for k in map(squash, x[0])}
        for want in "신의칙 권리남용 소멸시효 표현대리 채권자대위권 채권자취소권 사해행위 불법행위 부당이득 선의취득 점유취득시효 유치권 저당권 임대차 전세권 명의신탁 위헌법률심판 헌법소원 " \
                    "기소유예 미란다원칙 독수독과 위법수집증거 공소시효 정당방위 긴급피난 동시이행 과실상계 유류분 전문법칙 기판력 처분권주의 원고적격 신뢰보호원칙 경영판단의원칙".split():
            self.assertIn(want, have)

    def test_dictionary_ignores_laws_the_index_lacks(self):
        t = legal_terms.Terms(LawNames.build(["민법"]), {"민법": {}}, lambda law, sort: sort == 200)
        self.assertEqual(t.nick, {})
        self.assertEqual(t.of("신의칙").refs, (("민법", 200),))
        self.assertIsNone(t.of("소멸시효"))
        self.assertEqual(t.match("유치권")[0], [])


@unittest.skipUnless(HAVE_REAL and config.INDEX_DB.stat().st_size == 704_380_928, "공개한 색인이 없다")
class Real(unittest.TestCase):
    """공개한 law_search.sqlite 그대로. 원본이 있을 때와 없을 때(색인만 받은 사람) 모두 본다."""

    @classmethod
    def setUpClass(cls):
        cls.full = LegalDB()
        cls.addClassCleanup(cls.full.close)
        cls.alone = LegalDB(archive=Path(tempfile.gettempdir()) / "oyer-lex-no-such.db")
        cls.addClassCleanup(cls.alone.close)

    def test_the_four_reported_queries(self):
        for db in (self.full, self.alone):
            for q, law, sort, words in (("소멸시효 원용권자", "민법", 16200, ("소멸시효", "원용")), ("보증금 안 돌려줌", "주택임대차보호법", 302, ("보증금",)),
                                        ("김영란법", KIM, 500, ("청탁",)), ("신의칙", "민법", 200, ("신의",))):
                with self.subTest(q, archive=db is self.full):
                    r = db.search(q)
                    self.assertEqual((r["articles"][0]["law"], r["articles"][0]["sort"]), (law, sort))
                    self.assertEqual(len(r["decisions"]), 10)
                    for d in r["decisions"]:
                        self.assertTrue(d["brief"]["title"] and d["case_no"])
                    near = sum(any(w in squash(json.dumps(d, ensure_ascii=False)) for w in words) for d in r["decisions"])
                    self.assertGreaterEqual(near, 8 if db is self.full else 5)
        self.assertEqual(self.full.search("김영란법")["law_hit"]["law"], KIM)
        self.assertIn("97다22676", [d["case_no"] for d in self.full.search("소멸시효 원용권자")["decisions"][:3]])

    def test_the_words_the_student_audit_missed(self):
        """원본이 있을 때도, 색인만 받은 사람에게도 같다."""
        fair = "독점규제 및 공정거래에 관한 법률"
        house, shop = "주택임대차보호법", "상가건물 임대차보호법"
        for db in (self.full, self.alone):
            for q, want in (("어음수표", [("어음법", 100), ("어음법", 7500)]), ("어음 수표", [("어음법", 100), ("어음법", 7500)]), ("부당공동행위", [(fair, 4000)]), ("부당한 공동행위", [(fair, 4000)]),
                            ("담합", [(fair, 4000)]), ("임대차 대항력", [(house, 300), (shop, 300)]), ("임차권 대항력", [(house, 300), (shop, 300)]), ("상가 대항력", [(shop, 300)]),
                            ("주택임대차 대항력", [(house, 300)]), ("김영란법 금품", [(KIM, 800)])):
                with self.subTest(q, archive=db is self.full):
                    r = db.search(q)
                    got = [(x["law"], x["sort"]) for x in r["articles"]]
                    self.assertEqual(got[:len(want)], want)
                    self.assertEqual(len(got), len(set(got)))
                    self.assertTrue(r["articles"][0]["told"])
            self.assertIn(("수표법", 100), [(x["law"], x["sort"]) for x in db.search("어음수표")["articles"]])
            self.assertGreater(len(db.search("부당공동행위")["decisions"]), 2)

    def test_the_outcomes_the_audit_caught(self):
        """목록의 카드와 상세 화면이 같은 결론을 보인다."""
        for no, day, want in (("86도1570", "1986-10-28", "일부 파기환송"), ("2021다248893", "2025-09-11", "파기자판"), ("2022두53921", "2025-11-06", "일부 파기환송")):
            with self.subTest(no):
                card = next(d for d in self.full.search(no)["decisions"] if d["case_no"] == no)
                self.assertEqual(card["brief"]["result"], {"t": want, "turn": True})
                self.assertEqual(self.full.decision("대법원", no, day)["result"], {"t": want, "turn": True})

    def test_every_reference_exists_and_every_term_opens(self):
        db, titles = self.full, 0
        for said, law, sorts in legal_terms.raw_laws():
            self.assertIn(law, db.laws)
            self.assertEqual([s for s in sorts if (law, s) not in db.terms.nick[squash(said[0])].refs], [], law)
        for said, name, groups, _ in legal_terms.raw_terms():
            term = db.terms.of(said[0].rstrip("*")) or next(t for t in db.terms._by_key.values() if t.name == name)
            self.assertEqual(len(term.refs), sum(len(s) for _, s in groups), name)
            shown = db._term_articles([term])
            self.assertTrue(shown, name)
            titles += any(set(re.findall(r"[가-힣]{2,}", name)) & set(re.findall(r"[가-힣]{2,}", x["title"] or "")) for x in shown)
        self.assertGreater(titles, len(legal_terms.raw_terms()) // 2)

    def test_common_terms_have_articles_and_cases(self):
        for q in ("권리남용 표현대리 채권자대위권 사해행위 불법행위 부당이득 선의취득 점유취득시효 유치권 저당권 임대차 전세권 명의신탁 위헌법률심판 헌법소원 기소유예 미란다원칙 독수독과 "
                  "위법수집증거 공소시효 정당방위 긴급피난 보이스피싱 부당해고 유류분 기판력 원고적격 경영판단").split():
            with self.subTest(q):
                r = self.alone.search(q)
                self.assertTrue(r["articles"] and r["articles"][0].get("told"))
                self.assertGreater(len(r["decisions"]), 2)


if __name__ == "__main__":
    unittest.main()
