"""내 기록: 표시, 메모, 북마크, 복습 간격, 내보내기, O/X 카드."""
import json
import os
import stat
import tempfile
import threading
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

from support import StudyDB
import config
from ox_cards import OxCards
from study_db import DAILY_CAP, SESSION_SIZE, Conflict, StudyError, next_state, parse_ref, reanchor

A, B, P = "a:민법:10700", "a:상법:33503", "p:대법원:2000다38718:2001-05-08"
D0 = date(2026, 12, 29)


class StudyCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="oyer-lex-")
        self.path = Path(self._tmp.name) / "s.sqlite"
        self.day = D0
        self.db = StudyDB(self.path, today=lambda: self.day)

    def tearDown(self):
        self.db.close()
        self._tmp.cleanup()


class Records(StudyCase):
    def test_file_is_private_and_wal(self):
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(self.db._one("PRAGMA journal_mode")["journal_mode"], "wal")

    def test_ref_format(self):
        self.assertEqual(parse_ref(A)["sort"], 10700)
        self.assertEqual(parse_ref(P)["case_no"], "2000다38718")
        self.assertEqual(parse_ref("a:표준시에 관한 법률:1")["sort"], 1)          # 조문 번호가 없는 법의 전문
        for bad in ("", "a:민법", "a:민법:12", "x:민법:100", "p:지방법원:1:2001-01-01", "a:민법:100\n", None, 3, "a:" + "가" * 201 + ":100"):
            with self.subTest(bad), self.assertRaises(StudyError):
                parse_ref(bad)

    def test_highlights(self):
        i = self.db.add_highlight(A, 0, 0, 5, "요건", "의사표시는")["id"]
        self.db.add_highlight(A, 0, 3, 8, "함정", "시는 표의")                 # 겹치면 새것만 남는다
        self.db.add_highlight(A, 1, 0, 2, "예외", "전항")
        self.assertEqual([h["kind"] for h in self.db.mine(A)["highlights"]], ["함정", "예외"])
        self.assertFalse(self.db.delete_highlight(i))
        self.assertTrue(self.db.delete_highlight(self.db.mine(A)["highlights"][0]["id"]))
        for args in ((A, 0, 5, 5, "요건", "x"), (A, -1, 0, 1, "요건", "x"), (A, 0, 0, 1, "분홍", "x"), (P, 0, 0, 1, "요건", "x"), (A, 0, 0, 1, "요건", "")):
            with self.assertRaises(StudyError):
                self.db.add_highlight(*args)

    def test_note_conflict(self):
        n = self.db.put_note(A, "첫 메모", None)
        with self.assertRaises(Conflict) as c:
            self.db.put_note(A, "다른 기기의 메모", None)
        self.assertEqual(c.exception.current["body"], "첫 메모")
        self.db.put_note(A, "첫 메모", None)                                  # 같은 글을 다시 보낸 것은 충돌이 아니다
        now = self.db.mine(A)["note"]["updated_at"]
        self.assertEqual(self.db.put_note(A, "고친 메모\r\n둘째 줄", now)["body"], "고친 메모\n둘째 줄")
        self.assertIsNone(self.db.put_note(A, "  ", self.db.mine(A)["note"]["updated_at"]))
        self.assertIsNone(self.db.mine(A)["note"])
        self.assertTrue(n["updated_at"])
        with self.assertRaises(StudyError):
            self.db.put_note(A, "가" * 20_001, None)

    def test_bookmark_and_history(self):
        for _ in range(2):
            self.db.set_bookmark(P, True)
        self.assertEqual(len(self.db.lists()["bookmarks"]), 1)
        self.db.set_bookmark(P, False)
        self.assertFalse(self.db.mine(P)["bookmarked"])
        for n in range(305):
            self.db.touch(f"a:민법:{(n + 1) * 100}")
        self.db.touch(P)
        self.assertEqual(self.db._one("SELECT count(*) n FROM history")["n"], 300)
        self.assertEqual([h["ref"] for h in self.db.history("decision")], [P])

    def test_survives_reopen(self):
        self.db.put_note(B, "남는다", None)
        self.db.close()
        self.db = StudyDB(self.path, today=lambda: self.day)
        self.assertEqual(self.db.mine(B)["note"]["body"], "남는다")

    def test_parallel_writes(self):
        errs = []
        def work(k):
            try:
                for n in range(20):
                    self.db.add_highlight(f"a:민법:{k * 100 + 100}", n, 0, 2, "요건", "글자")
            except Exception as e:
                errs.append(e)
        ts = [threading.Thread(target=work, args=(k,)) for k in range(8)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual((errs, len(self.db.lists()["highlights"])), ([], 160))

    def test_reanchor_after_amendment(self):
        h = [{"para": 0, "s": 0, "e": 2, "quote": "취소"}]
        self.assertEqual(reanchor(h, [{"text": "취소한다"}])[0]["s"], 0)
        moved = reanchor(h, [{"text": "새 항"}, {"text": "이를 취소한다"}])[0]
        self.assertEqual((moved["para"], moved["s"], moved["e"]), (1, 3, 5))
        self.assertTrue(reanchor(h, [{"text": "취소와 취소"[1:] + " 취소"}])[0]["lost"])
        self.assertTrue(reanchor(h, [])[0]["lost"])


class Review(StudyCase):
    def test_what_cannot_be_opened_steps_aside(self):
        """자료가 바뀌어 없어진 조문은 하루 상한과 개수를 차지하지 않고, 기록은 그대로 남는다."""
        lost = [f"a:없는 법:{n * 100}" for n in range(1, DAILY_CAP + SESSION_SIZE + 2)]
        for ref in (*lost, A, B):
            self.db.add_review(ref)
        self.db._con.execute("UPDATE review_items SET due_on='2026-12-01', interval_days=100 WHERE ref LIKE 'a:없는 법:%'")
        self.db._con.execute("UPDATE review_items SET due_on='2026-12-01', interval_days=1 WHERE ref=?", (A,))
        self.db._con.execute("UPDATE review_items SET paused=1 WHERE ref=?", (lost[0],))
        self.db._con.execute("UPDATE review_items SET due_on='2099-01-01' WHERE ref=?", (lost[1],))
        self.db._con.execute("UPDATE review_items SET due_on='2099-01-02' WHERE ref=?", (B,))
        self.db.put_note(lost[2], "남길 메모", None)
        q = self.db.queue(opens=lambda ref: "없는" not in ref)
        self.assertEqual(([r["ref"] for r in q["items"]], q["due"], q["next_due"], q["capped"], q["paused"]), ([A], 1, "2099-01-02", False, []))
        self.assertEqual({r["ref"] for r in q["gone"]}, set(lost) - {lost[1]})                # 아직 날이 아닌 것은 그날 알린다
        self.assertEqual(q["total"], len(lost) + 2)
        self.assertEqual(q["skipped"], 0)
        # 하루 상한에 한 자리만 남았을 때, 펼치지 못해 건너뛴 것이 그 자리를 다시 차지하지 않는다
        for n in range(1, DAILY_CAP):
            self.db._con.execute("INSERT INTO review_log(ref,grade,day,at,before) VALUES(?,'sure',?,'','{}')", (f"a:민법:{n * 100 + 7}", self.day.isoformat()))
        self.db._con.execute("UPDATE review_items SET due_on='2026-12-01', interval_days=1 WHERE ref=?", (B,))
        opens = lambda ref: "없는" not in ref  # noqa: E731
        first = self.db.queue(opens=opens)
        self.assertEqual((len(first["items"]), first["due"]), (1, 2))
        stuck = first["items"][0]["ref"]
        then = self.db.queue(opens=opens, skip={stuck})
        self.assertEqual(([r["ref"] for r in then["items"]], then["due"], then["skipped"]), ([({A, B} - {stuck}).pop()], 1, 1))
        done = self.db.queue(opens=opens, skip={A, B})
        self.assertEqual((done["items"], done["due"], done["capped"], done["skipped"]), ([], 0, False, 2))
        self.assertEqual(self.db.queue(opens=opens)["due"], 2)                                 # 다시 열면 되돌아온다
        self.assertTrue(self.db.remove_review(lost[2]))
        self.assertEqual(self.db.mine(lost[2])["note"]["body"], "남길 메모")
        self.assertEqual(self.db.queue()["gone"], [])

    def item(self, **k):
        return {"interval_days": 10, "growth": 2.0, "lapses": 0, "reps": 3, "last_day": (D0 - timedelta(10)).isoformat(), **k}

    def test_interval_rules(self):
        sure, unsure, again = (next_state(self.item(), g, D0) for g in ("sure", "unsure", "again"))
        self.assertEqual((sure["interval_days"], sure["due_on"]), (20, (D0 + timedelta(20)).isoformat()))
        self.assertEqual(unsure["interval_days"], 5)                          # 애매함은 통과가 아니다
        self.assertEqual((again["interval_days"], again["lapses"]), (1, 1))
        self.assertEqual(next_state(self.item(last_day=(D0 - timedelta(15)).isoformat()), "sure", D0)["interval_days"], 30)
        self.assertLessEqual(next_state(self.item(interval_days=170), "sure", D0)["interval_days"], 180)
        self.assertEqual(next_state(self.item(last_day=D0.isoformat()), "sure", D0)["interval_days"], 1)
        with self.assertRaises(StudyError):
            next_state(self.item(), "easy", D0)

    def test_new_item_starts_tomorrow(self):
        self.db.add_review(A, "주의", "통정허위표시")
        self.assertEqual(self.db.queue()["items"], [])
        self.assertEqual(self.db.queue()["next_due"], (D0 + timedelta(1)).isoformat())
        self.day += timedelta(1)
        self.assertEqual(self.db.queue()["items"][0]["cue"], "통정허위표시")
        self.db.add_review(A, "오답")                                         # 단서를 지우지 않는다
        self.assertEqual(self.db.mine(A)["review"]["cue"], "통정허위표시")

    def test_four_lapses_pause_and_resume(self):
        self.db.add_review(A)
        for n in range(4):
            self.day += timedelta(1)
            r = self.db.grade(A, "again")
            self.db.grade(A, "again")                                        # 같은 날 두 번은 한 번으로 센다
        self.assertEqual((r["lapses"], r["paused"]), (4, 1))
        q = self.db.queue()
        self.assertEqual((q["due"], [x["ref"] for x in q["paused"]]), (0, [A]))
        self.assertTrue(self.db.resume_review(A))
        self.assertFalse(self.db.resume_review(A))
        self.assertEqual(self.db.mine(A)["review"]["paused"], 0)

    def test_undo(self):
        self.db.add_review(A)
        self.day += timedelta(1)
        before = self.db.review_items()
        first = self.db.grade(A, "again")["log_id"]
        last = self.db.grade(A, "sure")["log_id"]
        self.assertFalse(self.db.undo(first))
        self.assertTrue(self.db.undo(last) and self.db.undo(first))
        self.assertEqual(self.db.review_items(), before)
        self.assertFalse(self.db.undo(first))

    def test_backlog_is_small_and_freshest_first(self):
        for n in range(1, 61):
            self.db.add_review(f"a:민법:{n * 100}")
        self.db._con.execute("UPDATE review_items SET interval_days=1, due_on='2026-12-01'")
        self.db._con.execute("UPDATE review_items SET interval_days=60 WHERE ref='a:민법:5000'")
        q = self.db.queue()
        self.assertEqual((len(q["items"]), q["due"], q["items"][0]["ref"]), (SESSION_SIZE, 60, "a:민법:5000"))
        for r in self.db.review_items()[:DAILY_CAP]:
            self.db.grade(r["ref"], "sure")
        self.assertTrue(self.db.queue()["capped"])
        self.assertEqual(len(self.db.queue(extra=True)["items"]), SESSION_SIZE)

    def test_no_streak_or_points_stored(self):
        names = " ".join(r["sql"] or "" for r in self.db._all("SELECT sql FROM sqlite_master"))
        for word in ("streak", "point", "xp", "level", "badge"):
            self.assertNotIn(word, names.lower())

    def test_day_turns_at_four(self):
        at = lambda h: config.study_day(datetime(2026, 12, 29, h, 30, tzinfo=config.KST))
        self.assertEqual((at(3), at(4)), (date(2026, 12, 28), date(2026, 12, 29)))


class Ox(unittest.TestCase):
    def test_reads_only_good_lines(self):
        good = {"kind": "ox", "card_id": "c1", "front": "문장", "answer": "X", "back": "X. 풀이", "all_articles": ["제107조", "제839조의2"]}
        lines = [json.dumps(good, ensure_ascii=False), "{broken", "[]", json.dumps({**good, "answer": "?"}), json.dumps({**good, "kind": "cloze"})]
        with tempfile.TemporaryDirectory(prefix="oyer-lex-") as t:
            f = Path(t) / "cards.jsonl"
            f.write_text("\n".join(lines), "utf-8")
            ox = OxCards(f)
            self.assertEqual((ox.count(), ox.for_article("민법", 83902)[0]["answer"], ox.for_article("상법", 10700)), (1, "X", []))
            self.assertEqual(OxCards(Path(t) / "none.jsonl").for_article("민법", 10700), [])


if __name__ == "__main__":
    unittest.main()
