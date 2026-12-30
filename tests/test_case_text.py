"""판례 글의 짜임 찾기: 요지와 같은 대목, 신호어, 결론 가림막, 차례, 원심과 대법원의 구간."""
import unittest

from support import EVIL, RULE
from case_text import Outline, answer_veils, find_signals, find_zones, holding_units, judge_zone, match_keys, predicate_veils, sentences


def cut(text, spans):
    return [text[x["s"]:x["e"]] for x in spans]


class Keys(unittest.TestCase):
    def match(self, holding, *paras):
        return match_keys(holding_units(holding), [p if isinstance(p, tuple) else (p, True) for p in paras])

    def test_same_sentence_is_marked_whole(self):
        text = f"가. 앞 문장은 다르다. {RULE}(대법원 2001. 5. 1. 선고 2001다10 판결 등 참조). 뒤 문장도 다르다."
        got = self.match([f"[1] {RULE}."], text)[0]
        self.assertEqual(len(got), 1)
        self.assertIn(RULE, cut(text, got)[0])
        self.assertNotIn("앞 문장", cut(text, got)[0])
        self.assertNotIn("뒤 문장", cut(text, got)[0])

    def test_spacing_and_marks_do_not_matter(self):
        loose = RULE.replace(" ", "  ").replace(",", " ,")
        self.assertTrue(self.match([RULE], loose)[0])

    def test_short_or_unrelated_text_is_not_marked(self):
        self.assertEqual(self.match([RULE], "상고를 기각하고 상고비용은 패소자가 부담하도록 하여 관여 대법관의 일치된 의견으로 주문과 같이 판결한다.")[0], [])
        self.assertEqual(self.match([RULE], "취소의 의사표시가 상대방에게 도달하면")[0], [])
        self.assertEqual(self.match([], RULE)[0], [])

    def test_case_name_alone_is_not_a_key(self):
        name = "대법원 2008. 11. 20. 선고 2007다27670 전원합의체 판결(이하 ‘2008년 전원합의체 판결’이라 한다)"
        self.assertEqual(self.match([f"{name}은 유지될 수 없다."], f"쟁점은 {name}을 유지할 것인지, 그렇지 않다면 무엇을 기준으로 새로 정할 것인지이다.")[0], [])

    def test_opinions_do_not_mix(self):
        dissent = "취소한 때부터만 효력을 잃는다고 볼 수 없는 특별한 근거는 어디에도 적혀 있지 않으므로 다수의견에 찬성할 수 없다"
        got = self.match([f"[1] [다수의견] {RULE}.", f"[반대의견] {dissent}."], (f"{dissent}.", True), (f"{dissent}.", False), (f"{RULE}.", False))
        self.assertEqual([bool(x) for x in got], [False, True, False])

    def test_unit_labels(self):
        u = holding_units(["[1] 첫째.", "이어진 글.", "[2] [다수의견] 둘째.", "[반대의견] 셋째."])
        self.assertEqual([(x["label"], x["opinion"], x["law"]) for x in u], [("[1]", None, True), ("[2]", "다수의견", True), ("[2]", "반대의견", False)])


class Signals(unittest.TestCase):
    def kinds(self, text):
        return [(text[x["s"]:x["e"]], x["k"]) for x in find_signals(text)]

    def test_each_kind(self):
        for text, want in (
                ("다만, 예외가 있다.", ("다만", "turn")), ("그러므로 원고의 청구는 이유 없다.", ("그러므로", "end")), ("따라서 그렇다.", ("따라서", "end")),
                ("이를 취소할 수 없다.", ("취소할 수 없다", "end")), ("무효로 보아야 한다.", ("보아야 한다", "end")),
                ("정당한 사유에 해당한다.", ("해당한다", "end")), ("이에 해당하지 아니한다(대법원 판결 참조).", ("해당하지 아니한다", "end")),
                ("특별한 사정이 없는 한 유효하다.", ("특별한 사정이 없는 한", "turn")), ("증명책임은 원고에게 있다.", ("증명책임", "proof")),
                ("원심에는 법리를 오해한 것이다.", ("법리를 오해한", "rule")), ("법리오해의 위법", ("법리오해", "rule")),
                ("원심판결을 파기환송 하였다.", ("파기환송", "rule")), ("상고를 기각한다.", ("상고를 기각한다", "rule"))):
            with self.subTest(text):
                self.assertIn(want, self.kinds(text))

    def test_not_inside_other_words(self):
        for text in ("보다만 하다.", "해당 토지는 넓다.", "수 있다고 주장하는 원고", "그 다만한 사정"):
            with self.subTest(text):
                self.assertEqual([k for k in self.kinds(text) if k[1] in ("turn", "end")], [])

    def test_spans_are_ordered_and_apart(self):
        text = f"그러나 {EVIL} 다만, 이를 취소할 수 없다. 따라서 상고를 모두 기각한다. " * 30
        got, end = find_signals(text), 0
        self.assertGreater(len(got), 100)
        for x in got:
            self.assertTrue(end <= x["s"] < x["e"] <= len(text))
            end = x["e"]


class Veils(unittest.TestCase):
    def test_answers(self):
        t = "취소할 수 있는지 여부(적극) 및 그 시기(원칙적 소극) / 준거법(=행위지법) (2001. 1. 1.)"
        self.assertEqual(cut(t, answer_veils(t)), ["(적극)", "(원칙적 소극)", "(=행위지법)"])
        self.assertEqual(answer_veils("적극적으로 다투는지 여부"), [])

    def test_predicates(self):
        t = "제3자에게 그 취소를 대항할 수 없다. 이 경우 처음부터 무효로 보아야 한다(대법원 판결 참조). 짧다."
        got = cut(t, predicate_veils(t))
        self.assertEqual(len(got), 2)
        self.assertTrue(got[0].endswith("수 없다") and got[1].endswith("한다"))


class Structure(unittest.TestCase):
    def test_outline_needs_a_running_order(self):
        o = Outline()
        rows = ["1. 사실관계", "가. 계약", "나. 해제", "2. 판단", "가. 법리", "(1) 원칙", "(2) 예외", "7. 엉뚱한 번호", "2001. 5. 1. 계약하였다.", "3. 결론"]
        got = [o.feed(r) for r in rows]
        self.assertEqual([g and g[0] for g in got], [0, 1, 1, 0, 1, 2, 2, None, None, 0])
        self.assertEqual(got[0][1], "1. 사실관계")

    def test_long_head_is_cut_from_the_source(self):
        text = "1. " + "긴 제목 " * 40
        label = Outline().feed(text)[1]
        self.assertTrue(label.endswith("…") and text.startswith(label[:-1]))

    def test_zones(self):
        for text, want in (
                ("원심은 이 사건 매매가 유효하다고 판단하였다.", "lower"),
                ("원심의 이러한 판단은 정당하고 거기에 법리를 오해한 위법이 없다.", "fine"),
                ("원심판결에는 법리를 오해하여 판결에 영향을 미친 잘못이 있다.", "wrong"),
                ("원심의 판단은 그대로 수긍하기 어렵다.", "wrong"), ("원심에 위법이 있다고 할 수 없다.", "fine"), ("원고는 돈을 빌려주었다.", None)):
            with self.subTest(text):
                self.assertEqual(judge_zone(text), want)
        t = "원심은 유효하다고 판단하였다. 그러나 원심판결에는 법리를 오해하여 판결에 영향을 미친 잘못이 있다."
        self.assertEqual([z["k"] for z in find_zones(t)], ["lower", "wrong"])

    def test_sentences_keep_dates_and_marks_together(self):
        t = "대법원 2001. 5. 1. 선고 판결은 옳다. 가. 다음을 본다."
        self.assertEqual([t[a:b] for a, b in sentences(t)][0], "대법원 2001. 5. 1. 선고 판결은 옳다.")


if __name__ == "__main__":
    unittest.main()
